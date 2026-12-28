"""Публикация масок из доверенной CAD-среды в штатную очередь проверки и «Здание»."""

from __future__ import annotations

import asyncio
import hashlib
import re
from collections import Counter
from uuid import UUID

from pydantic import BaseModel, ConfigDict
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.cad_monolith import MonolithPagesFile
from app.contracts.cad_slab_preview import (
    CadBuildingMasksRead,
    CadMaskSourceRead,
    CadMaskVerticalRead,
    CadSlabPreviewRead,
)
from app.core.config import Settings
from app.domain import JobStatus, JobType
from app.errors import DomainError, ErrorCode
from app.models import CadMonolithSheet, DocumentRevision, Job, Project, Sheet
from app.services import (
    cad,
    cad_floor_contact,
    cad_mask_site,
    cad_monolith,
    cad_site_drafts,
    cad_slab_preview,
    feature_flags,
    jobs,
)
from app.services.cad_mask_site import VERTICAL_CLASSES as VERTICAL_CLASSES
from app.services.cad_mask_site import visual as _visual
from app.services.cad_monolith_regions import SheetRegionContext
from app.storage.base import ObjectNotFoundError, ObjectStorage, StorageUnavailableError

MAX_BYTES = cad.MAX_JSON_ARTIFACT_BYTES


class MaskSet(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    pdf: cad_slab_preview.Digest
    snapshot: cad_slab_preview.Digest
    document: MonolithPagesFile
    slabs: cad_slab_preview.SlabInputs | None


def _verticals(
    raw: bytes,
    digest: str,
    preview: CadSlabPreviewRead,
    projections: dict[str, cad_mask_site.Projection] | None = None,
    plans: dict[str, cad_mask_site.PlanCheck] | None = None,
) -> dict[str, list[CadMaskVerticalRead]]:
    """Геометрия из того же неизменяемого комплекта, что и плиты; без повторов этажей."""
    if hashlib.sha256(raw).hexdigest() != digest:
        raise ValueError("Повреждён комплект масок")
    bundle = MaskSet.model_validate_json(raw)
    slabs = bundle.slabs
    if (
        slabs is None
        or bundle.pdf != preview.source_sha256
        or bundle.snapshot != preview.snapshot_sha256
        or hashlib.sha256(slabs.model_dump_json().encode()).hexdigest() != preview.inputs_sha256
    ):
        raise ValueError("Маски от другого среза плит")
    if plans is not None:
        cad_mask_site.collect_plans(bundle.document, plans, slabs)
    result: dict[str, list[CadMaskVerticalRead]] = {}
    for page in bundle.document.pages:
        width, height = page.diagnostics.page_size_pt
        rotation = page.diagnostics.rotation
        for el in page.elements:
            key = el.details.get("view")
            if (
                projections is not None
                and el.element_class in ("slab", "foundation")
                and isinstance(key, str)
                and key in preview.shapes_m
                and key.startswith(f"{page.page}.")
            ):
                alignment = slabs.views[key]
                projections[key] = cad_mask_site.Projection(
                    (width, height),
                    alignment.mm_per_pt,
                    alignment.offset_mm,
                    section=bundle.document.sections.get(alignment.grid),
                )
            if (
                el.element_class not in VERTICAL_CLASSES
                or el.outside_grid
                or not isinstance(key, str)
                or key not in preview.shapes_m
            ):
                continue
            view = slabs.views[key]
            if (
                not key.startswith(f"{page.page}.")
                or el.details.get("mask_sha256") != view.mask_sha256
            ):
                raise ValueError("Вертикаль от другого вида")
            polygons = [
                [
                    [view.point_m(*_visual(x, y, width, height, rotation)) for x, y in ring]
                    for ring in poly
                ]
                for poly in el.polygons_pt
            ]
            result.setdefault(key, []).append(
                CadMaskVerticalRead(id=el.id, kind=el.element_class, polygons_m=polygons)
            )
    return result


def _validate(bundle: MaskSet, revision: DocumentRevision) -> dict[int, SheetRegionContext]:
    if bundle.pdf != revision.source_sha256 or not cad.is_pdf(revision):
        raise ValueError("Другой PDF")
    contexts: dict[int, SheetRegionContext] = {}
    seen: set[str] = set()
    slabs = bundle.slabs
    if slabs and (slabs.snapshot != bundle.snapshot or slabs.pdf != bundle.pdf):
        raise ValueError("Неверная связь со срезом плит")
    for page in bundle.document.pages:
        diag = page.diagnostics
        width, height = diag.page_size_pt
        if min(width, height) <= 0 or diag.rotation not in (0, 90, 180, 270):
            raise ValueError("Рамка листа")
        n = page.page
        if n in contexts or not page.elements or not diag.region_candidates:
            raise ValueError("Повтор или неполный лист")
        boxes = []
        for i, region in enumerate(diag.region_candidates, 1):
            x, y, u, v = region.bounds_norm
            if region.roi != i or not (0 <= x < u <= 1 and 0 <= y < v <= 1):
                raise ValueError("Рамка вида")
            boxes.append(region.bounds_norm)
        contexts[n] = SheetRegionContext(n, boxes, [], [])
        ids: set[str] = set()
        counts = Counter(e.element_class for e in page.elements)
        if counts != {k: t.n for k, t in page.totals.items()}:
            raise ValueError("Счётчики масок")
        for el in page.elements:
            if el.id in ids or not el.polygons_pt:
                raise ValueError("Повтор или пустой элемент")
            ids.add(el.id)
            for polygon in el.polygons_pt:
                if not polygon:
                    raise ValueError("Нет контура")
                for ring in polygon:
                    if len(ring) < 4 or ring[0] != ring[-1]:
                        raise ValueError("Разомкнутая маска")
                    for x, y in ring:
                        x, y = _visual(x, y, width, height, diag.rotation)
                        if not (0 <= x <= width and 0 <= y <= height):
                            raise ValueError(f"Маска за листом {n}")
            if slabs and el.element_class in VERTICAL_CLASSES:
                key = str(el.details.get("view"))
                if key in slabs.views and (
                    not key.startswith(f"{n}.")
                    or el.details.get("mask_sha256") != slabs.views[key].mask_sha256
                ):
                    raise ValueError("Вертикаль от другого вида")
            if slabs and el.element_class in ("slab", "foundation"):
                key = str(el.details.get("view"))
                if key not in slabs.views or not key.startswith(f"{n}.") or key in seen:
                    raise ValueError("Нет связи плиты с видом")
                view = slabs.views[key]
                roi = int(key.split(".")[1])
                if roi > len(diag.region_candidates):
                    raise ValueError("Нет вида плиты")
                region = diag.region_candidates[roi - 1]
                if (
                    view.grid not in region.building_axes
                    or len(region.building_axes) != view.grid_count
                    or el.details.get("mask_sha256") != view.mask_sha256
                ):
                    raise ValueError("Другая маска или сетка")
                for part, expected in zip(el.polygons_pt, view.rings_pt, strict=True):
                    for actual, control in zip(part, expected, strict=True):
                        for (x, y), (a, b) in zip(actual, control, strict=True):
                            x, y = _visual(x, y, width, height, diag.rotation)
                            if abs(x - a) + abs(y - b) > 1e-7:
                                raise ValueError("Плита не совпадает с маской")
                seen.add(key)
    if not contexts or (slabs and seen != slabs.views.keys()):
        raise ValueError("Неполный срез")
    return contexts


async def publish(
    session: AsyncSession,
    storage: ObjectStorage,
    settings: Settings,
    project_id: UUID,
    revision_id: UUID,
    data: bytes,
    previous: str | None,
    *,
    dry_run: bool = False,
) -> dict[str, object]:
    if len(data) > MAX_BYTES:
        raise ValueError("Срез превышает допустимый размер")
    project = await session.get(Project, project_id)
    if project is None:
        raise ValueError("Проект недоступен")
    flags = await feature_flags.evaluate_all(
        session, settings, feature_flags.EvaluationContext(workspace_id=project.workspace_id)
    )
    if not flags["cad.export"].value:
        raise ValueError("CAD выключен")
    await session.get(DocumentRevision, revision_id, with_for_update=True)
    revision = await cad_slab_preview.current_revision(session, project, revision_id)
    bundle = MaskSet.model_validate_json(data)
    contexts = _validate(bundle, revision)
    available = set(
        await session.scalars(select(Sheet.page_index).where(Sheet.revision_id == revision_id))
    )
    if any(n - 1 not in available for n in contexts):
        raise ValueError("Нет страницы PDF для масок")
    digest = hashlib.sha256(data).hexdigest()
    latest = await cad_monolith.latest_job(
        session, workspace_id=project.workspace_id, project_id=project_id, revision_id=revision_id
    )
    published = await cad_monolith.published_masks(session, latest)
    active = cad.current_result(published or latest) if latest is not None else {}
    if active.get("mask_inputs_sha256") == digest:
        return active
    active_sha = active.get("mask_inputs_sha256")
    if active.get("stage_mode") == "auto_masks":
        active_sha = active.get("monolith_pages_sha256")
    if active_sha != previous:
        raise ValueError("Изменился активный срез: укажите его SHA-256 в --previous")
    if await session.scalar(
        select(Job.id).where(
            Job.job_type == JobType.CAD_MONOLITH,
            Job.project_id == project_id,
            Job.payload["revision_id"].astext == str(revision_id),
            Job.status.in_([JobStatus.QUEUED, JobStatus.RUNNING]),
        )
    ):
        raise ValueError("Обработка ревизии уже идёт")
    rows = (
        await session.scalars(
            select(CadMonolithSheet)
            .where(CadMonolithSheet.revision_id == revision_id)
            .with_for_update()
        )
    ).all()
    if any(r.mask_status == "approved" or r.page_index not in contexts for r in rows):
        raise ValueError("Срез не покрывает все листы или есть принятые маски")
    pages = sorted(contexts)
    if dry_run:
        preview = (
            cad_slab_preview.assemble(bundle.slabs.model_dump_json().encode(), revision)
            if bundle.slabs
            else None
        )
        return {
            "mask_inputs_sha256": digest,
            "counts": {"pages": len(pages)},
            "slabs_sha256": preview.inputs_sha256 if preview else None,
        }
    job = await jobs.enqueue(
        session,
        job_type=JobType.CAD_MONOLITH,
        workspace_id=project.workspace_id,
        project_id=project_id,
        payload={
            "revision_id": str(revision_id),
            "stage_mode": "mask_snapshot",
            "page_indexes": pages,
            "generator_version": cad_monolith.recorded_version(bundle.document.generator_version),
            # Снимок заменяет публикацию, а не решения людей: следующий авторазбор должен их знать.
            "edited_pages": sorted(cad_monolith.edited_pages(published or latest, rows))
            if latest
            else [],
        },
    )
    await jobs.start(session, job=job, stage="mask_snapshot")
    prefix = f"workspaces/{project.workspace_id}/projects/{project.id}/revisions/{revision_id}"
    key = f"{prefix}/cad_monolith/{job.id}/inputs.json"
    await storage.put_bytes(key, data, content_type="application/json")
    if await cad_monolith._read_storage_bytes(storage, key) != data:
        raise ValueError("Ошибка записи среза")
    preview = None
    if bundle.slabs is not None:
        preview = await cad_slab_preview.publish(
            storage, project, revision, bundle.slabs.model_dump_json().encode()
        )
    supported: list[int] = []
    multi: list[int] = []
    scaled: list[int] = []
    notes = {r.page_index: list(r.qa_notes) for r in rows}
    for page in bundle.document.pages:
        grids = cad_monolith._region_grids(page)
        if all(g.axes and not g.warnings for g in grids):
            supported.append(page.page)
        if len(grids) > 1:
            multi.append(page.page)
        elif (
            page.scale
            and page.scale.confirmed
            and page.scale.mm_per_pt
            and page.scale.mm_per_pt > 0
        ):
            scaled.append(page.page)
        if page.page not in supported:
            note = "Проверьте сетку осей вида"
            if note not in notes.setdefault(page.page, []):
                notes[page.page].append(note)
    count, hashes = await cad_monolith.publish_pages(
        session,
        storage,
        workspace_id=project.workspace_id,
        project_id=project.id,
        revision_id=revision_id,
        job_id=job.id,
        attempt=job.attempt,
        document=bundle.document,
        region_contexts=contexts,
        region_document=bundle.document,
        force_needs_review=set(pages),
        extra_qa_notes=notes,
    )
    for n, sha in hashes.items():
        path = cad_monolith.masks_storage_key(
            project.workspace_id, project_id, revision.id, job.id, job.attempt, n
        )
        if hashlib.sha256(await cad_monolith._read_storage_bytes(storage, path)).hexdigest() != sha:
            raise ValueError("Ошибка проверки масок")
    result: dict[str, object] = {
        "result_status": cad_monolith.RESULT_READY,
        "attempt": job.attempt,
        "stage_mode": "mask_snapshot",
        "input_sha256": bundle.pdf,
        "mask_inputs_sha256": digest,
        "mask_inputs_key": key,
        "slabs_sha256": preview.inputs_sha256 if preview else None,
        "processed_pages": pages,
        "page_indexes": pages,
        "axes_pages": supported,
        "scaled_pages": scaled,
        "region_axis_pages": pages,
        "region_supported_pages": supported,
        "region_multi_grid_pages": multi,
        "polygons_sha256": {str(n): sha for n, sha in hashes.items()},
        "counts": {
            "pages": count,
            "with_masks": len(hashes),
            "elements": sum(len(p.elements) for p in bundle.document.pages),
        },
    }
    await jobs.succeed(session, job=job, payload={"cad_result": result})
    return result


async def building(
    session: AsyncSession,
    storage: ObjectStorage,
    project: Project,
    *,
    projections: dict[str, cad_mask_site.Projection] | None = None,
    plans: dict[str, cad_mask_site.PlanCheck] | None = None,
) -> CadBuildingMasksRead:
    snapshots = await session.scalars(
        select(Job)
        .where(
            Job.workspace_id == project.workspace_id,
            Job.project_id == project.id,
            Job.job_type == JobType.CAD_MONOLITH,
            Job.status == JobStatus.SUCCEEDED,
            Job.payload["stage_mode"].astext.in_(["mask_snapshot", "auto_masks"]),
        )
        .order_by(Job.created_at.desc(), Job.id.desc())
    )
    sources: list[CadMaskSourceRead] = []
    drafts = []
    seen: set[UUID] = set()
    preview = None
    site = None
    automatic: list[tuple[Job, DocumentRevision, CadMaskSourceRead]] = []
    for job in snapshots:
        revision_id = UUID(job.payload["revision_id"])
        if revision_id in seen:
            continue
        seen.add(revision_id)
        try:
            revision = await cad_slab_preview.current_revision(session, project, revision_id)
        except ValueError:
            continue
        result = cad.current_result(job)
        sheets = await cad_monolith.list_revision_sheets(
            session,
            workspace_id=project.workspace_id,
            project_id=project.id,
            revision_id=revision_id,
        )
        auto = job.payload.get("stage_mode") == "auto_masks"
        if (
            sheets.published_job_id != job.id
            or result.get("input_sha256") != revision.source_sha256
            or [s.page_index for s in sheets.sheets] != result.get("processed_pages")
        ):
            raise DomainError(ErrorCode.CAD_RESULT_NOT_READY)
        sources.append(
            CadMaskSourceRead(
                job_id=job.id,
                revision_id=revision_id,
                filename=revision.source_filename,
                sha256=result["monolith_pages_sha256" if auto else "mask_inputs_sha256"],
                sheets=sheets.sheets,
            )
        )
        if projections is None:
            try:
                drafts.extend(
                    await cad_site_drafts.read(
                        storage, project, revision.source_sha256, sources[-1]
                    )
                )
            except (ValueError, ObjectNotFoundError):
                pass  # Необязательная проба не блокирует исходные маски.
            except StorageUnavailableError as exc:
                raise DomainError(ErrorCode.STORAGE_UNAVAILABLE) from exc
        sha = None if auto else result.get("slabs_sha256")
        if auto and (result.get("region_supported_pages") or result.get("line_view_pages")):
            automatic.append((job, revision, sources[-1]))
        raw = None
        if preview is None and isinstance(sha, str) and re.fullmatch("[a-f0-9]{64}", sha):
            preview = await cad_slab_preview.read(storage, project, revision, sha)
            try:
                raw = await cad_monolith._read_storage_bytes(storage, result["mask_inputs_key"])
                preview.verticals_m = await asyncio.to_thread(
                    _verticals, raw, sources[-1].sha256, preview, projections, plans
                )
            except (ValueError, ObjectNotFoundError) as exc:
                raise DomainError(
                    ErrorCode.CAD_RESULT_NOT_READY,
                    "Проверьте контуры КР: обновите страницу или повторите расчёт тома",
                ) from exc
            except StorageUnavailableError as exc:
                raise DomainError(ErrorCode.STORAGE_UNAVAILABLE) from exc
        # Контролю пары этажей не нужна отдельная схема площадки.
        if projections is None and site is None and (auto or raw is not None):
            try:
                site = await cad_mask_site.read_site(
                    storage, project, revision, job, sources[-1].sha256, raw
                )
            except (ValueError, ObjectNotFoundError):
                # Схема обзора необязательна, реестр и расчёт от неё не зависят.
                continue
            except StorageUnavailableError as exc:
                raise DomainError(ErrorCode.STORAGE_UNAVAILABLE) from exc
    from app.services import cad_volume_assembly

    # Полистовой контроль остаётся на своей публикации. Межтомовый обзор
    # строится отдельно и только на полном наборе актуальных авторазборов.
    volumes: list[cad_volume_assembly.Volume] = []
    combine = (
        projections is None
        and plans is None
        and preview is None
        and 2 <= len(automatic) == len(sources) <= 16
    )
    budget = 128 * 1024 * 1024
    assembly_issue = None
    automatic_preview = False
    for job, revision, source in automatic:
        if preview is not None and not combine:
            break
        # Не переносим привязки из тома, в котором не собрался ни один этаж.
        frames: dict[str, cad_mask_site.Projection] = {}
        checks: dict[str, cad_mask_site.PlanCheck] = {}
        try:
            data = await cad_mask_site.auto_artifact(storage, job, revision.id, source.sha256)
            budget -= len(data)
            if budget < 0:
                assembly_issue = "Контуры томов вместе больше 128 МиБ"
                combine = False
                volumes.clear()
            candidate = await asyncio.to_thread(
                cad_mask_site.automatic_floors,
                data,
                revision,
                source,
                frames if projections is not None else None,
                checks if plans is not None else None,
                volumes if combine else None,
            )
            if candidate is not None and preview is None:
                preview = candidate
                automatic_preview = True
                if projections is not None:
                    projections.update(frames)
                if plans is not None:
                    plans.update(checks)
        except (ValueError, ObjectNotFoundError):
            # Необязательная проекция не должна блокировать реестр масок.
            assembly_issue = "Не удалось проверить контуры одного из томов"
            combine = False
        except StorageUnavailableError as exc:
            if preview is not None:
                assembly_issue = "Не удалось прочитать все тома из хранилища"
                combine = False
                break
            raise DomainError(ErrorCode.STORAGE_UNAVAILABLE) from exc
    building_masks = CadBuildingMasksRead(
        project_id=project.id,
        sources=sources,
        preview=preview,
        site=site,
        drafts=sorted(drafts, key=lambda d: (d.isolated, d.title)),
    )
    if combine and len(volumes) == len(automatic):
        assemblies, building_masks.assembly_holds = await asyncio.to_thread(
            cad_volume_assembly.assemble, volumes
        )
        for assembly in assemblies:
            await cad_floor_contact.check(session, assembly)
            if reason := cad_volume_assembly.contact_hold(assembly):
                building_masks.assembly_holds[assembly.grid] = reason
            else:
                building_masks.assemblies.append(assembly)
    elif projections is None and plans is None and len(sources) > 1 and preview is not None:
        # При раннем отказе известны только корпуса из доступной поэтажной пробы.
        if len(sources) > 16:
            reason = "За один раз можно сопоставить не более 16 томов"
        elif len(automatic) < len(sources):
            eligible = {source.job_id for _, _, source in automatic}
            missing = next(s for s in sources if s.job_id not in eligible)
            reason = (
                f"Для совмещения подходят тома: {len(automatic)} из {len(sources)}. "
                f"В «{missing.filename}» нет авторазбора с привязанными видами. "
                "Проверьте оси, масштаб и отметки"
            )
        else:
            reason = assembly_issue or "Не удалось построить паспорта всех томов"
        building_masks.assembly_holds = {row.grid: reason for row in preview.floors}
    if automatic_preview and preview is not None:
        await cad_floor_contact.check(session, preview)
    return building_masks
