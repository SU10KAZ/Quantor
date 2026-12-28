"""Балка в черновике. Только часть ниже своей плиты. Двойной объём не допускается."""

from dataclasses import replace
from math import isfinite
from typing import TypedDict, TypeGuard

from app.contracts.cad_monolith import (
    MonolithElementFile,
    MonolithPagesFile,
    MonolithPlanView,
)
from app.contracts.cad_slab_preview import CadSheetBuildingRead
from app.services import cad_sheet_bodies as bodies
from app.services.cad_sheet_axes import Seat, SheetView
from app.services.cad_sheet_volumes import _ZONE_NUMBER
from app.services.model_ifc import ModelSolid
from kr_beam_fit import fit
from kr_beam_labels import classify
from kr_ifc_audit_contacts import Prism
from kr_recovery import _position
from kr_retry import solid, source
from kr_section_evidence import assess_plate
from shapely import Polygon, STRtree
from shapely.errors import ShapelyError


class Record(TypedDict, total=False):
    gid: str
    view: str
    tag: str
    ambiguous: bool
    zone: str


Row = dict[str, object]
Candidate = tuple[int, ModelSolid, Polygon, Row]


def _number(value: object) -> TypeGuard[int | float]:
    return (type(value) is int or type(value) is float) and isfinite(value)


def section(e: MonolithElementFile) -> tuple[int, int, int, float]:
    d = e.details
    if d.get("reason"):
        raise ValueError(d["reason"])
    label, point = d.get("label"), d.get("label_pt")
    if (
        d.get("section_source") != "own_label"
        or not isinstance(label, str)
        or not label.strip()
        or not isinstance(point, (list, tuple))
        or len(point) not in (2, 4)
        or not all(map(_number, point))
    ):
        raise ValueError("no_own_label")
    thickness = d.get("slab_t_mm")
    if not isinstance(thickness, (list, tuple)) or len(thickness) != 1:
        raise ValueError("variable_slab")
    w, h, t, length = d.get("b_mm"), d.get("h_mm"), thickness[0], d.get("length_mm")
    if (
        type(w) is not int
        or type(h) is not int
        or type(t) is not int
        or type(length) is not int
        or min(w, length, t) <= 0
        or h <= t
    ):
        raise ValueError("invalid_depth")
    v = d.get("volume_below_slab_m3")
    if not _number(v) or v <= 0:
        raise ValueError("volume_unknown")
    # length_mm — приведённая длина после вырезов. CAD считает объём по
    # площади части. В fit сверяются и исходный, и итоговый контуры.
    return w, h, t, v


def _host(
    name: str,
    plan: MonolithPlanView,
    raw: Polygon,
    near: list[Prism],
    records: list[Record],
    top: int,
    thickness: int,
) -> tuple[Prism, str]:
    # Вторая плита в том же слое, даже иной толщины, делает выбор неоднозначным.
    hosts = [
        p
        for p in near
        if p.slab
        and p.top > top - thickness
        and p.bottom < top
        and p.polygon.relate_pattern(raw, "2********")
    ]
    if len(hosts) != 1:
        raise ValueError("no_unique_host")
    host = hosts[0]
    record = records[host.index]
    if (
        record["view"] != name
        or record.get("zone")
        or host.top != top
        or host.bottom != top - thickness
    ):
        raise ValueError("no_unique_host")
    pid = record["tag"].rsplit(":", 1)[0].removeprefix(f"{name}:")
    plate = plan.plates.get(pid)
    if (
        not host.usable
        or not plate
        or plate.mm != thickness
        or plate.top_mm not in (None, top)
        or plan.repeats.get(pid)
        or assess_plate(plate, top, None)["status"] != "confirmed"
    ):
        raise ValueError("unconfirmed_plate")
    return host, pid


class _Masks:
    """Спорные места вида, в том числе оставшиеся без тела в 3D."""

    def __init__(self, view: SheetView, seat: Seat) -> None:
        self.zones: set[int] = set()
        self.parts: list[tuple[MonolithElementFile, Polygon]] = []
        for e in view.elements:
            kind = e.element_class
            if kind == "zone" and (match := _ZONE_NUMBER.fullmatch(e.id)):
                self.zones.add(int(match[2]))
            if kind not in (
                "zone",
                "unresolved_zone",
                "capital",
                "slab_hole",
                "slab",
                "foundation",
            ) and not bodies.disputed(e):
                continue
            parts, _, _ = bodies._shape(view, seat, e)
            if not parts:
                raise ValueError("missing_mask")
            for part in parts:
                rings = [
                    [(round(x * 1000), round(y * 1000)) for x, y in ring]
                    for ring in part
                ]
                self.parts.append((e, Polygon(rings[0], rings[1:])))
        self.tree = STRtree([p for _, p in self.parts])

    def check(
        self, plan: MonolithPlanView, pid: str, raw: Polygon, shape: Polygon, row: Row
    ) -> None:
        if not self.zones.issuperset(plan.plates[pid].zones):
            raise ValueError("missing_zone")
        for i in sorted(self.tree.query(raw)):
            e, p = self.parts[int(i)]
            if e.id == pid and e.element_class in ("slab", "foundation"):
                continue
            # Край отверстия мог быть обрезан по плите. Спор толщины обрезкой не снимаем.
            target = shape if e.element_class == "slab_hole" else raw
            if not p.is_valid or p.relate_pattern(target, "2********"):
                row["conflict"] = e.id
                raise ValueError("mask_conflict")


def beams(
    model: CadSheetBuildingRead,
    doc: MonolithPagesFile,
    prisms: list[Prism],
    solids: list[ModelSolid],
    records: list[Record],
) -> tuple[list[Candidate], list[Row]]:
    views, seats = _position(model, doc)
    tree = STRtree([p.polygon for p in prisms])
    bodies_for_fit = [
        replace(p, usable=False) if records[p.index].get("ambiguous") else p
        for p in prisms
    ]
    pending: list[Candidate] = []
    rows: list[Row] = []
    for name, view in views.items():
        plan = view.plan
        seat = seats[name][0]
        masks = None
        for e in view.elements:
            if e.element_class != "beam":
                continue
            volume = e.details.get("volume_below_slab_m3")
            row: Row = {
                "view": name,
                "element": e.id,
                "label": e.details.get("label"),
                "source_m3": volume if _number(volume) else None,
                "shape_m3": None,
                "trimmed_mm2": None,
            }
            rows.append(row)
            try:
                w, h, t, vol = section(e)
                row.update(label_pt=e.details["label_pt"], b_mm=w, h_mm=h, slab_t_mm=t)
                check = classify(row["label"], w, h)
                row["section_check"] = check
                if not check["ok"]:
                    raise ValueError(f"section_{check['code']}")
                if (
                    len(plan.tops_mm) != 1
                    or plan.repeats.get(e.id)
                    or plan.reason
                    or plan.note
                    or plan.part_note
                ):
                    raise ValueError("ambiguous_level")
                top = plan.tops_mm[0]
                lo, hi = top - h, top - t
                raw = source(view, seat, e)
                row["raw_m3"] = raw.area * (hi - lo) / 1e9
                near = [bodies_for_fit[int(i)] for i in sorted(tree.query(raw))]
                host, pid = _host(name, plan, raw, near, records, top, t)
                parent = host.index
                row["plate"] = records[parent]["gid"]
                shape, hits = fit(raw, host, near, lo, vol, row)
                if masks is None:
                    masks = _Masks(view, seat)
                masks.check(plan, pid, raw, shape, row)
                row["contacts"] = sorted(records[i]["gid"] for i in hits)
                cuts = [k for k in ("host", "body") if row[f"{k}_trim_mm2"]]
                row["reason"] = "_".join([*cuts, "trim"]) if cuts else "exact"
                why = f"{e.details['label']}. Ниже плиты {t} мм, ширина {w} мм"
                if cuts:
                    why += f". Снято по границам {row['trimmed_mm2']} мм²"
                item = solid(
                    solids[parent], f"{name}:{e.id}:1", "beam", shape, lo, hi, why
                )
                pending.append((parent, item, shape, row))
            except (ValueError, ShapelyError) as exc:
                row.update(decision=str(exc), reason=str(exc))
    accepted = []
    for i, (parent, item, shape, row) in enumerate(pending):
        if any(
            i != j
            and item.z_top > other.z_bottom
            and item.z_bottom < other.z_top
            and shape.relate_pattern(p, "2********")
            for j, (_, other, p, _) in enumerate(pending)
        ):
            row.update(decision="beam_overlap", reason="beam_overlap")
        else:
            row.update(decision="preview", tag=item.key)
            accepted.append((parent, item, shape, row))
    return accepted, rows
