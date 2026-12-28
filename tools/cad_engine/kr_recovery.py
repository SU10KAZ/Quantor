"""Повторная проверка недостающих высот на телах одной локальной группы КР."""

from collections import Counter, defaultdict

from app.contracts.cad_monolith import MonolithPagesFile
from app.contracts.cad_slab_preview import CadSheetBuildingRead
from app.services import cad_sheet_axes as axes
from app.services import cad_sheet_bodies as bodies
from app.services import cad_sheet_building as building
from app.services import cad_sheet_volumes as volumes
from kr_height_recovery import HeightIndex
from kr_ifc_audit_contacts import Prism
from kr_section_evidence import assess_plate
from kr_section_pages import SectionBook
from shapely import MultiPolygon, Polygon


def _position(model: CadSheetBuildingRead, doc: MonolithPagesFile):
    keys = {v.view for v in model.views}
    if model.reference:
        keys.add(model.reference)
    views = {}
    for page in sorted(doc.pages, key=lambda p: p.page):
        plans = page.diagnostics.plan_views
        if not plans:
            continue
        for plan in plans.views:
            k = str(page.page) if plan.roi is None else f"{page.page}.{plan.roi}"
            if k in keys:
                if k in views:
                    raise ValueError("Неоднозначный исходный вид")
                views[k] = axes.sheet_view(page, plan, k)
    seats, refused, anchor = building._seat(list(views.values()), None)
    if anchor != model.reference or refused or set(seats) != keys:
        raise ValueError("Не воспроизводится привязка группы")
    for v in model.views:
        seat, frame, _ = seats[v.view]
        if (frame, seat.common, round(seat.residual, 1)) != (
            v.frame,
            v.common_axes,
            v.residual_mm,
        ):
            raise ValueError("Изменилась привязка вида")
    return views, seats


def _sources(model, views, book):
    levels = {z for v in model.views for z in views[v.view].plan.tops_mm}
    pages = {int(k.split(".")[0]) for k in views}
    sections = book.candidates(levels, pages)
    plates = {}
    for v in model.views:
        plan = views[v.view].plan
        for pid, plate in plan.plates.items():
            for top in sorted(set(plan.tops_mm)):
                z = (
                    plate.top_mm
                    if len(plan.tops_mm) == 1 and plate.top_mm is not None
                    else top
                )
                # Лист с общими отметками не подтверждает сетку. Не подмешиваем его в основание.
                item = dict(assess_plate(plate, z, None))
                item["view"] = v.view
                item["plate"] = pid
                item["top_mm"] = z
                item["section_checks"] = [
                    {
                        "page": sec.page,
                        "code": assess_plate(plate, z, sec)["evidence"]["section"][
                            "code"
                        ],
                    }
                    for sec in sections
                    if z in sec.labels
                ]
                plates[v.view, pid, z] = item
    return plates, sections


def _policy(row, plan, other, proofs):
    # Нельзя использовать совпадение проекции, если движок сообщил о пропуске этажа.
    if row["source_reason"] != "above_thickness_unknown":
        return "source_not_resolved"
    if (
        plan.reason
        or plan.note
        or plan.part_note
        or other.reason
        or other.note
        or other.part_note
    ):
        return "view_disputed"
    if (
        len(other.tops_mm) != 1
        or len(plan.floors) != 1
        or len(other.floors) != 1
        or other.floors[0] != plan.floors[0] + 1
    ):
        return "adjacency_unproved"
    if not proofs or any(not p or p["status"] != "confirmed" for p in proofs):
        return "plate_not_confirmed"
    if any(p["evidence"]["plate"]["zones"] for p in proofs):
        return "check_local_zone"
    return "review_height"


def recovery(
    model: CadSheetBuildingRead,
    doc: MonolithPagesFile,
    records: list[dict],
    prisms: list[Prism],
    book: SectionBook,
) -> dict:
    if model.source_sha256 != book.source_sha256:
        raise ValueError("Исходный PDF не соответствует модели")
    views, seats = _position(model, doc)
    plates, sections = _sources(model, views, book)
    targets = defaultdict(set)
    for i, (p, r) in enumerate(zip(prisms, records, strict=True)):
        if p.index != i:
            raise ValueError("Нарушена нумерация тел")
        if p.slab:
            targets[r["view"]].add(i)
    index = HeightIndex(prisms)
    checks = []
    for p, r in zip(prisms, records, strict=True):
        if p.slab:
            continue
        a = index.predict_existing(p.index)
        predicted = a["height_mm"]
        actual = p.top - p.bottom
        checks.append(
            {
                "gid": r["gid"],
                "view": r["view"],
                "height_mm": actual,
                "to_slab_mm": predicted,
                "reason": a["reason"],
                "delta_mm": None if predicted is None else predicted - actual,
                "neighbors": [records[i]["gid"] for i in a["neighbors"]],
            }
        )
    rows = []
    for v in model.views:
        view = views[v.view]
        plan = view.plan
        elements = {
            e.id: e for e in view.elements if e.element_class in volumes._UPRIGHTS
        }
        for key, parts in plan.uprights.items():
            if not any(x.height_mm is None for x in parts):
                continue
            row = {
                "view": v.view,
                "element": key,
                "decision": "complex_parts",
                "source_reason": parts[0].reason,
            }
            rows.append(row)
            if len(parts) != 1 or parts[0].share != 1 or plan.repeats.get(key):
                continue
            u = parts[0]
            row.update(above=u.above, candidate_mm=u.candidate_mm)
            if len(plan.tops_mm) != 1:
                row["decision"] = "not_single_level"
                continue
            z = plan.tops_mm[0]
            row["base_mm"] = z
            if u.above not in targets or u.above == v.view:
                row["decision"] = "no_target_slab"
                continue
            if key not in elements:
                row["decision"] = "no_source_profile"
                continue
            e = elements[key]
            try:
                bodies._kind(view, e)
                shape, _, _ = bodies._shape(view, seats[v.view][0], e)
                polygon = MultiPolygon(
                    [
                        Polygon(
                            [(x * 1000, y * 1000) for x, y in a[0]],
                            [[(x * 1000, y * 1000) for x, y in hole] for hole in a[1:]],
                        )
                        for a in shape
                    ]
                )
            except ValueError:
                row["decision"] = "invalid_source_profile"
                continue
            result = index.assess(
                v.frame,
                z,
                polygon,
                target_indices=targets[u.above],
                candidate_mm=u.candidate_mm,
            )
            ids = result["neighbors"]
            row["geometry"] = {**result, "neighbors": [records[i]["gid"] for i in ids]}
            if result["status"] != "supported":
                row["decision"] = result["reason"]
                continue
            proofs = [
                plates.get(
                    (u.above, records[i]["tag"].rsplit(":", 2)[-2], prisms[i].top)
                )
                for i in ids
            ]
            row["decision"] = _policy(row, plan, views[u.above].plan, proofs)
            if u.continues or u.above_unconfirmed or u.above_same_fill:
                row["decision"] = "upper_source_disputed"
            if row["decision"] == "review_height":
                row["proposed_height_mm"] = result["height_mm"]
    return {
        "mode": "review_only",
        "height_checks": checks,
        "section_pages": [
            {"page": s.page, "grid_verified": False, "labels": s.labels}
            for s in sections
        ],
        "plates": list(plates.values()),
        "uprights": rows,
        "decisions": dict(Counter(x["decision"] for x in rows)),
    }
