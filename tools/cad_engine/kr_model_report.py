"""Контроль одной версии тел КР. Уровень в плане и контакт в пространстве — разные факты."""

from collections import Counter
from math import fsum, isclose

from app.contracts.cad_monolith import MonolithPagesFile
from app.contracts.cad_slab_preview import CadSheetBuildingRead
from kr_gap_levels import LevelIndex
from kr_gap_series import series
from kr_gap_spatial import SpatialIndex
from kr_ifc_audit_contacts import Prism


def source_views(model: CadSheetBuildingRead, doc: MonolithPagesFile | None) -> dict:
    """Только посаженные виды группы. В т. ч. те, у которых нет ни одного тела."""
    if doc is None:
        return {}
    frames = {v.view: v.frame for v in model.views}
    built = {(f.view, f.top_mm) for f in model.floors}
    result = {}
    for page in doc.pages:
        plans = page.diagnostics.plan_views
        if not plans:
            continue
        for plan in plans.views:
            key = str(page.page) if plan.roi is None else f"{page.page}.{plan.roi}"
            if key not in frames:
                continue
            if key in result:
                raise ValueError(f"Два исходных вида с одним ключом {key}")
            pending = Counter(
                (u.above, u.reason or "height_unknown")
                for parts in plan.uprights.values()
                for u in parts
                if u.height_mm is None or u.above_unconfirmed or u.reason
            )
            result[key] = {
                "frame": frames[key],
                "tops_mm": sorted(set(plan.tops_mm)),
                "without_floor_mm": sorted(
                    {z for z in plan.tops_mm if (key, z) not in built}
                ),
                "source": plan.source,
                "title": plan.title,
                "note": plan.note,
                "reason": plan.reason,
                "part_note": plan.part_note,
                "excluded": model.excluded.get(key, []),
                "plate_issues": dict(
                    Counter(
                        p.reason or "thickness_unconfirmed"
                        for p in plan.plates.values()
                        if not p.confirmed or p.mm is None or p.reason
                    )
                ),
                "height_issues": [
                    {"above": a, "reason": r, "parts": n}
                    for (a, r), n in sorted(
                        pending.items(), key=lambda pair: (pair[0][0] or "", pair[0][1])
                    )
                ],
            }
    if frames.keys() != result.keys():
        raise ValueError("Исходные маски не содержат всех посаженных видов")
    return result


def interval_evidence(levels, sources, frame, low, high):
    item = dict(levels.explain(frame, low, high))
    item["source_only"] = [
        {"view": k, "top_mm": z}
        for k, v in sorted(sources.items())
        if v["frame"] == frame
        for z in v["without_floor_mm"]
        if low < z < high
    ]
    if item["source_only"]:
        item["model_code"] = item["code"]
        item["code"] = "source_levels_missing_in_model"
        item["note"] = (
            "В исходном плане есть отметка без этажа в модели. Проверьте высоты, толщины и посадку по разрезу."
        )
    return item


def report(
    model: CadSheetBuildingRead,
    doc: MonolithPagesFile | None,
    group: str,
    records: list[dict],
    prisms: list[Prism],
) -> dict:
    """Реестр с теми же GlobalId и объёмами, что у тел для IFC. Одна локальная группа."""
    if len({r["gid"] for r in records}) != len(records):
        raise ValueError("Повтор GlobalId")
    spatial = SpatialIndex(prisms)
    levels = LevelIndex(model)
    sources = source_views(model, doc)
    intervals = {}
    faces = []
    for i, (p, r) in enumerate(zip(prisms, records, strict=True)):
        if (p.index, p.bottom, p.top) != (i, r["z0"], r["z1"]) or not isclose(
            p.polygon.area * (p.top - p.bottom) / 1e9,
            r["volume"],
            abs_tol=1e-9,
            rel_tol=1e-12,
        ):
            raise ValueError("Тело не соответствует записи модели")
        if p.slab:
            continue
        for side, z in (("bottom", p.bottom), ("top", p.top)):
            if r[side]["neighbors"]:
                continue
            e = spatial.explain(p.index, side)
            if e["code"] == "contact":
                raise ValueError("Разные результаты проверки точного контакта")
            ids = e["neighbors"]
            row = {
                "group": group,
                "frame": p.frame,
                "gid": r["gid"],
                "view": r["view"],
                "side": side,
                "z_mm": z,
                "code": e["code"],
                "gap_mm": e["gap_mm"],
                "coverage": e["coverage"],
                "neighbors": sorted(records[j]["gid"] for j in ids),
            }
            gap = e["gap_mm"]
            if gap is not None:
                low, high = (z - gap, z) if side == "bottom" else (z, z + gap)
                key = f"{p.frame}:{low}:{high}"
                if key not in intervals:
                    intervals[key] = interval_evidence(
                        levels, sources, p.frame, low, high
                    )
                row["interval"] = key
                # Связь между видами по диагностике генератора. Не привязка частей в плане.
                near = {records[j]["view"] for j in ids}
                below, above = (
                    (near, {r["view"]}) if side == "bottom" else ({r["view"]}, near)
                )
                row["view_links"] = [
                    dict(view=k, **entry)
                    for k in sorted(below)
                    for entry in sources.get(k, {}).get("height_issues", [])
                    if entry["above"] in above
                ]
            faces.append(row)
    return {
        "schema": "quantor.kr.review.v1",
        "group": group,
        "revision_id": str(model.revision_id),
        "masks_sha256": model.masks_sha256,
        "source_sha256": model.source_sha256,
        "generator": model.generator_version,
        "accepted": False,
        "elements": len(records),
        "source_views": sources,
        "intervals": intervals,
        "faces": faces,
        "series": series(faces),
        "face_counts": dict(Counter(f["code"] for f in faces)),
        "body_sum_m3": fsum(r["volume"] for r in records),
    }
