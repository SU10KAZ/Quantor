"""Трассировка и готовность объектов сверки ВОР (ADR-0081)."""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from typing import Final
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.cad_clashes import (
    Box,
    ClashDecisionState,
    ClashItemRead,
    ClashSeverity,
    ClashType,
)
from app.contracts.cad_vor import CadVorLinkRead
from app.contracts.vor_fill import (
    VorCompletenessFlag,
    VorElementContribution,
    VorFillItemRead,
    VorFillRead,
    VorKrArStatus,
    VorObjectRead,
    VorSourceFloorRead,
    VorTraceEntryRead,
    VorTracePageRead,
    VorVerificationStatus,
)
from app.contracts.vor_fill import VorReadinessRead as BaseReadiness
from app.models import Project
from app.services import cad_partitions, cad_vor_import, vor_fill
from app.storage.base import ObjectStorage

_STATUS: Final[tuple[VorVerificationStatus, ...]] = (
    "hold_do_not_guess",
    "clash_open",
    "incomplete",
    "review_pending",
    "assumed",
    "verified",
)
_SEVERITY: Final = tuple(ClashSeverity)  # От блокирующей до информационной.
type _Clash = ClashItemRead | tuple[str, ClashSeverity]


class VorReadinessRead(BaseReadiness):
    """Счётчики групп, включая причины, для которых нет отдельного флага неполноты."""

    kr_ar_conflicts: int
    suppressed_ar_count: int
    unlinked_objects: int
    double_allocation_count: int


def worst_verification_status(statuses: Iterable[VorVerificationStatus]) -> VorVerificationStatus:
    return min(statuses, key=_STATUS.index, default="review_pending")


def _category(name: str) -> str:
    text = cad_vor_import.normalize_text(name)
    # «С армированием» и «с опалубкой» уточняют основную работу.
    work = re.split(r"\bс (?:армир|опалуб)", text, maxsplit=1)[0]
    if re.search(r"\b(?:опалуб|formwork)", work):
        return "formwork"
    if re.search(r"\b(?:арматур|армир|rebar)", work):
        return "rebar"
    if re.search(r"\b(?:бетон|железобетон|монолит|concrete)", text):
        return "monolith"
    kind = cad_vor_import.extended_kind_hint(text)
    return "monolith" if kind == "slab" else kind or text


def detect_double_allocation_risks(
    links: Iterable[CadVorLinkRead | VorFillItemRead], objects_by_key: Mapping[str, VorObjectRead]
) -> dict[str, list[str]]:
    """Повтор одной связи и разные работы в одной единице не дублируют объём."""
    seen: dict[tuple[str, str, str], UUID] = {}
    risks: dict[str, list[str]] = {}
    for link in links:
        raw = link.item.unit
        unit = raw if raw in ("m3", "m2", "m", "pcs") else vor_fill.normalize_unit(raw)
        if isinstance(link, VorFillItemRead):
            unit = link.unit or unit
        if not unit:
            continue
        category = _category(link.item.name)
        keys = [link.group_key] if isinstance(link, CadVorLinkRead) else link.group_keys
        for key in keys:
            if key not in objects_by_key:
                continue
            if seen.setdefault((key, unit, category), link.item.id) != link.item.id:
                risks[key] = ["double_allocation_risk"]
    return risks


def _parts(obj: VorObjectRead) -> Iterable[VorElementContribution]:
    if obj.contributions:
        yield from obj.contributions
        return
    # Прежняя сводка знает только группу на виде. Не распределяем её итог между листами.
    amounts = obj.quantities if len(obj.sources) == 1 else []
    flags = obj.completeness_flags
    for source in obj.sources:
        floors: Sequence[VorSourceFloorRead | None] = source.floors or (None,)
        for floor in floors:
            yield VorElementContribution(
                element_id=obj.group_key,
                discipline=obj.discipline or ("KR" if obj.kind == "kr_monolith" else "AR"),
                source_authority=obj.source_authority,
                resolution_source=cad_partitions.resolution_source(obj.door_height_source),
                revision_id=source.revision_id,
                job_id=source.job_id,
                page_index=source.page_index,
                view=source.view,
                sheet_label=source.label,
                sheet_state=source.state,
                storey_floor=floor.floor if floor else None,
                storey_label=floor.label if floor else None,
                quantities=floor.quantities if floor else amounts,
                completeness_flags=flags if floor else (*flags, "unknown_floor_assignment"),
            )


def _status(obj: VorObjectRead, flags: set[VorCompletenessFlag]) -> VorVerificationStatus:
    statuses: list[VorVerificationStatus] = []
    if obj.verification_status:
        statuses.append(obj.verification_status)
    elif vor_fill.awaiting(obj):
        statuses.append("review_pending")
    if obj.kr_ar_status == "conflict_hold" or flags & {"hold_do_not_guess", "kr_ar_conflict"}:
        statuses.append("hold_do_not_guess")
    if flags & {"open_clash_critical", "open_clash_major"}:
        statuses.append("clash_open")
    missing = {
        "missing_height",
        "missing_thickness",
        "missing_material",
        "lintel_no_volume",
        "window_infill_unassigned",
        "unit_mismatch",
    }
    split = obj.split
    partial = split is not None and (split.accepted_incomplete or split.review_incomplete)
    if obj.incomplete or partial or flags & missing:
        statuses.append("incomplete")
    if flags & {"unaccepted_sheet", "unapproved_view", "open_remark", "split_unavailable"}:
        statuses.append("review_pending")
    if "skill_assumption" in flags or obj.door_height_source == "assumption":
        statuses.append("assumed")
    return worst_verification_status(statuses or ["verified"])


def _annotate(
    part: VorElementContribution, remarks: Iterable[str], clashes: Iterable[_Clash]
) -> VorElementContribution:
    flags = set(part.completeness_flags)
    if part.sheet_state is not None and part.sheet_state != "done":
        flags.add("unaccepted_sheet")
    if part.view_approved is False:
        flags.add("unapproved_view")
    if part.resolution_source == "skill_assumption" or part.assumption_ids:
        flags.add("skill_assumption")
    ids = set(part.open_remark_ids).union(remarks)
    if ids:
        flags.add("open_remark")
    fingerprints = set(part.clash_fingerprints)
    severities = [part.max_clash_severity] if part.max_clash_severity else []
    for clash in clashes:
        if isinstance(clash, ClashItemRead):
            if clash.decision_state == ClashDecisionState.DISMISSED:
                continue
            fingerprint, severity = clash.clash_fingerprint, clash.severity
        else:
            fingerprint, severity = clash
        fingerprints.add(fingerprint)
        severities.append(severity)
    if ClashSeverity.BLOCKER in severities:
        flags.add("open_clash_critical")
    if ClashSeverity.MAJOR in severities:
        flags.add("open_clash_major")
    return part.model_copy(
        update={
            "open_remark_ids": tuple(sorted(ids)),
            "clash_fingerprints": tuple(sorted(fingerprints)),
            "max_clash_severity": min(severities, key=_SEVERITY.index, default=None),
            "completeness_flags": tuple(sorted(flags)),
        }
    )


def exported_guid(part: VorElementContribution) -> str | None:
    if part.ifc_namespace in ("model_ifc", "ifc_core"):
        return ClashItemRead.valid_ifc_guid(part.global_id)
    return None


def build_trace_entries(
    objects: Iterable[VorObjectRead],
    *,
    ifc_guid_map: Mapping[str, str] | None = None,
    ifc_namespace: str | None = None,
    ifc_build_id: str | None = None,
    open_remarks_by_key: Mapping[str, Sequence[str]] | None = None,
    clashes_by_key: Mapping[str, Sequence[_Clash]] | None = None,
) -> list[VorTraceEntryRead]:
    """Адрес IFC задаёт выгрузка. Замечания и коллизии можно передать по группе или элементу."""
    entries: list[VorTraceEntryRead] = []
    remarks = open_remarks_by_key or {}
    clashes = clashes_by_key or {}
    for obj in objects:
        for part in _parts(obj):
            keys = (obj.group_key, part.element_id)
            part = _annotate(
                part,
                (r for key in keys for r in remarks.get(key, ())),
                (c for key in keys for c in clashes.get(key, ())),
            )
            flags = set(part.completeness_flags)
            guid = ClashItemRead.valid_ifc_guid((ifc_guid_map or {}).get(part.element_id))
            if guid is None:
                flags.add("missing_ifc_export")
            else:
                flags.discard("missing_ifc_export")
            entries.append(
                VorTraceEntryRead(
                    group_key=obj.group_key,
                    kind=obj.kind,
                    title=obj.title,
                    verification_status=_status(obj, flags | set(obj.completeness_flags)),
                    kr_ar_status=obj.kr_ar_status,
                    contribution=part.model_copy(
                        update={
                            "global_id": guid,
                            "ifc_namespace": ifc_namespace if guid else None,
                            "ifc_build_id": ifc_build_id if guid else None,
                            "completeness_flags": tuple(sorted(flags)),
                        }
                    ),
                )
            )
    return entries


def paginate_trace(
    entries: Iterable[VorTraceEntryRead],
    *,
    limit: int = 200,
    offset: int = 0,
    status_filter: VorVerificationStatus | None = None,
    floor_filter: int | None = None,
) -> VorTracePageRead:
    limit, offset = min(max(1, limit), 500), max(0, offset)
    page: list[VorTraceEntryRead] = []
    total = 0
    for entry in entries:
        if status_filter is not None and entry.verification_status != status_filter:
            continue
        if floor_filter is not None and entry.contribution.storey_floor != floor_filter:
            continue
        if offset <= total < offset + limit:
            page.append(entry)
        total += 1
    return VorTracePageRead(entries=page, total=total, offset=offset, limit=limit)


def build_readiness(fill_read: VorFillRead) -> VorReadinessRead:
    """Одна группа входит в один статус и учитывается один раз по каждой причине."""
    objects = {obj.group_key: obj for obj in fill_read.objects}
    risks = detect_double_allocation_risks(fill_read.items, objects)
    by_status = dict.fromkeys(_STATUS, 0)
    by_flag: Counter[VorCompletenessFlag] = Counter()
    suppressed = 0
    for key, obj in objects.items():
        flags = set(obj.completeness_flags)
        if key in risks:
            flags.add("double_allocation_risk")
        if obj.kr_ar_status == "conflict_hold":
            flags.add("kr_ar_conflict")
        excluded = obj.kr_ar_status == "ar_suppressed_by_kr"
        for part in _parts(obj):
            flags.update(_annotate(part, (), ()).completeness_flags)
            if not exported_guid(part):
                flags.add("missing_ifc_export")
            excluded |= part.source_authority == "ar_suppressed_by_kr"
        suppressed += int(excluded)
        by_flag.update(sorted(flags))
        by_status[_status(obj, flags)] += 1
    return VorReadinessRead(
        total_objects=len(objects),
        by_status=by_status,
        by_flag=dict(by_flag),
        kr_ar_conflicts=by_flag["kr_ar_conflict"],
        suppressed_ar_count=suppressed,
        unlinked_objects=len(objects.keys() & {obj.group_key for obj in fill_read.unlinked}),
        double_allocation_count=by_flag["double_allocation_risk"],
    )


def _overlaps(a: Box, b: Box) -> bool:
    return a[0] < b[2] and a[2] > b[0] and a[1] < b[3] and a[3] > b[1]


def _floor_number(label: str) -> int | None:
    # Подпись одиночного этажа из format_floor_title. Диапазон не раскрываем наугад.
    match = re.search(r"(?:^| · )(-?\d{1,4}) эт\.(?:$| \(по листу )", label)
    return int(match[1]) if match else None


async def _apply_authority(
    session: AsyncSession, storage: ObjectStorage, project: Project, objects: list[VorObjectRead]
) -> list[VorObjectRead]:
    """Только готовая сверка. Адрес этажа подтверждает отчёт по этой ревизии и странице."""
    from app.services import monolith_report
    from app.services.vor_fill_kr_monolith import ViewKey, arbitrate_kr_ar

    report = await monolith_report.view(session, storage, project)
    if report.stale or not report.floors:
        return objects
    groups: dict[tuple[UUID, int], set[str]] = defaultdict(set)
    decisions: dict[tuple[str, int], VorKrArStatus] = {}
    for floor in report.floors:
        groups[floor.revision_id, floor.page - 1].add(floor.group_key)
        number = _floor_number(floor.label)
        if number is None:
            continue
        key = floor.group_key, number
        if floor.outcome == "diverged":
            decisions[key] = "conflict_hold"
        elif floor.outcome == "matched" and floor.source == "kr":
            decisions.setdefault(key, "kr_confirmed")
    if not decisions:
        return objects
    buildings: dict[ViewKey, str] = {}
    for obj in objects:
        for source in obj.sources:
            names = groups.get((source.revision_id, source.page_index))
            if names and len(names) == 1:
                buildings[source.revision_id, source.page_index, source.view] = next(iter(names))
    return arbitrate_kr_ar(objects, decisions, buildings=buildings)


def _matches(part: VorElementContribution, clash: ClashItemRead) -> bool:
    if part.building_key and part.building_key != clash.group_key:
        return False
    if part.elevation_mm is not None and clash.elevation_mm is not None:
        if part.elevation_mm != clash.elevation_mm:
            return False
    elif part.storey_floor is not None and _floor_number(clash.floor_label) != part.storey_floor:
        return False
    ar = part.discipline == "AR"
    guid = clash.global_id_ar if ar else clash.global_id_kr
    if guid and part.global_id:
        return guid == part.global_id
    box = clash.ar_bbox_pt if ar else clash.kr_bbox_pt
    return bool(box and part.bbox_pt and _overlaps(part.bbox_pt, box))


_AR_WORK: Final = {
    ClashType.MASONRY_IN_KR_CONCRETE: "masonry",
    ClashType.MASONRY_UNSUPPORTED: "masonry",
    ClashType.DOOR_IN_KR_CONCRETE: "door",
    ClashType.DOOR_OPENING_MISMATCH: "door",
    ClashType.MONOLITH_CONCRETE_OFFSET: "monolith",
}


def _unique_groups(objects: Sequence[VorObjectRead]) -> dict[tuple[str, int, str], str]:
    """В сводке без рамок коллизия относится к группе только при единственном кандидате."""
    groups: dict[tuple[str, int, str], set[str]] = defaultdict(set)
    for obj in objects:
        kind = obj.group_key.partition("|")[0]
        if kind.startswith("monolith_"):
            kind = "monolith"
        for source in obj.sources:
            ref = f"{source.revision_id}:{source.page_index + 1}:{source.view}"
            for level in source.floors:
                if level.floor is not None:
                    groups[ref, level.floor, kind].add(obj.group_key)
    return {key: next(iter(values)) for key, values in groups.items() if len(values) == 1}


async def prepare_objects(
    session: AsyncSession,
    storage: ObjectStorage,
    project: Project,
    objects: list[VorObjectRead],
    *,
    kr_authority: bool,
    with_clashes: bool,
    selected_keys: set[str] | None = None,
) -> list[VorObjectRead]:
    """Загружаем замечания и решения один раз на запрос, только для выбранных групп."""
    from app.services import cad_clash_decisions, cad_clash_report, cad_remark_list

    all_objects = objects
    if selected_keys is not None:
        objects = [obj for obj in objects if obj.group_key in selected_keys]
    if not objects:
        return []
    if kr_authority:
        objects = await _apply_authority(session, storage, project, objects)
    remarks: dict[str, list[tuple[str, Box]]] = defaultdict(list)
    current = await cad_remark_list.current_remarks(
        session, workspace_id=project.workspace_id, project_id=project.id
    )
    for row in await cad_remark_list.list_items(session, current):
        if row.status == "open" and row.fixed_at is None:
            ref = f"{row.revision_id}:{row.page_index + 1}:{row.view}"
            remarks[ref].append((row.remark_key, row.bbox_pt))
    by_view: dict[str, list[ClashItemRead]] = defaultdict(list)
    by_floor: dict[tuple[str, int, str], list[ClashItemRead]] = defaultdict(list)
    if with_clashes:
        report = await cad_clash_report.view(session, storage, project)
        if report and not report.stale:
            report = await cad_clash_decisions.attach_decisions(session, project.id, report)
            unique = _unique_groups(all_objects)
            for clash in report.clashes:
                kind = _AR_WORK.get(clash.clash_type)
                number = _floor_number(clash.floor_label)
                if kind and number is not None and clash.ar_sheet_ref:
                    key = unique.get((clash.ar_sheet_ref, number, kind))
                    if key:
                        by_floor[clash.ar_sheet_ref, number, key].append(clash)
                for address in (clash.ar_sheet_ref, *(clash.kr_sheet_ref or "").split(",")):
                    if address:
                        by_view[address].append(clash)
    if not remarks and not by_view:
        return objects
    result: list[VorObjectRead] = []
    for obj in objects:
        parts: list[VorElementContribution] = []
        for part in _parts(obj):
            ref = ""
            if part.page_index is not None:
                ref = f"{part.revision_id}:{part.page_index + 1}:{part.view}"
            ids = [
                key
                for key, box in remarks.get(ref, ())
                if part.bbox_pt is None or _overlaps(part.bbox_pt, box)
            ]
            found = [c for c in by_view.get(ref, ()) if _matches(part, c)]
            if part.element_id == obj.group_key and part.storey_floor is not None:
                found.extend(by_floor.get((ref, part.storey_floor, obj.group_key), ()))
            parts.append(_annotate(part, ids, found))
        result.append(obj.model_copy(update={"contributions": tuple(parts)}))
    return result
