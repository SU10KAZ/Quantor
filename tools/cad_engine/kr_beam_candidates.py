"""Повторная проверка балок по исходным маскам до округления посадки до мм."""

from dataclasses import dataclass

from app.contracts.cad_monolith import MonolithElementFile
from app.services.cad_sheet_axes import Seat, SheetView
from kr_beam_fit import _profile, fit
from kr_beam_labels import classify
from kr_beam_review import Record, Row, _host, _Masks, section
from kr_ifc_audit_contacts import Prism
from shapely import Polygon, STRtree, union_all
from shapely.errors import ShapelyError


@dataclass(frozen=True)
class Proposal:
    view: str
    key: str
    z0: int
    z1: int
    shape: Polygon
    evidence: Row


def _parts(view: SheetView, seat: Seat, element: MonolithElementFile) -> list[Polygon]:
    if element.outside_grid or not element.polygons_pt:
        raise ValueError("ambiguous_profile")
    local = seat.part(view, element)
    result = []
    for group in element.polygons_pt:
        rings = [
            [
                tuple(
                    round(t, 3) for t in local.point((view.scale * x, -view.scale * y))
                )
                for x, y in ring
            ]
            for ring in group
        ]
        if not rings:
            raise ValueError("missing_ring")
        poly = Polygon(rings[0], rings[1:])
        if not poly.is_valid or poly.area < 1:
            raise ValueError("invalid_profile")
        result.append(poly)
    return result


def _under_plate(raw: Polygon, plate: list[Polygon]) -> Polygon:
    # plan_beams.volume учитывает части свыше 2% площади. Здесь контролируем
    # суммарную потерю, запрещаем разрезы и изменения внутренних колец.
    shape = raw.intersection(union_all(plate))
    if (
        not isinstance(shape, Polygon)
        or shape.area < 0.98 * raw.area
        or len(shape.interiors) != len(raw.interiors)
        or any(not any(r.equals(h) for h in shape.interiors) for r in raw.interiors)
    ):
        raise ValueError("plate_mask_loss")
    return shape


def _fit(
    raw: Polygon, host: Prism, near: list[Prism], lo: int, volume: float, row: Row
) -> tuple[Polygon, list[int]]:
    try:
        return fit(raw, host, near, lo, volume, row)
    except ValueError as exc:
        if str(exc) != "profile_precision":
            raise
    # После пересечения косых граней округление в IFC может вывести вершину наружу.
    # Отступ в единицу точности записи допустим лишь при повторной сверке границ и объёма.
    clipped = raw.intersection(host.polygon)
    for p in near:
        if p.top > lo and p.bottom < host.bottom:
            clipped = clipped.difference(p.polygon)
    inner = _profile(raw, clipped.buffer(-0.001, join_style="mitre"))
    check: Row = {}
    shape, contacts = fit(inner, host, near, lo, volume, check)
    row.update(
        inset_mm=0.001, shape_m3=check["shape_m3"], trimmed_mm2=raw.area - shape.area
    )
    return shape, contacts


def candidates(
    view: SheetView,
    seat: Seat,
    missing: set[str],
    prisms: list[Prism],
    records: list[Record],
    tree: STRtree,
) -> tuple[list[Proposal], dict[str, str]]:
    """Один привязанный вид. Индекс построен по всем слоям одной группы, включая спорные."""
    result: list[Proposal] = []
    refused: dict[str, str] = {}
    plan = view.plan
    masks = None
    elements = {e.id: e for e in view.elements}
    if len(elements) != len(view.elements):
        raise ValueError("duplicate_element")
    for key in sorted(missing):
        e = elements[key]
        if e.element_class != "beam":
            raise ValueError("not_beam")
        try:
            w, h, t, vol = section(e)
            check = classify(e.details["label"], w, h)
            if not check["ok"]:
                raise ValueError("section_" + check["code"])
            if (
                len(plan.tops_mm) != 1
                or plan.reason
                or plan.note
                or plan.part_note
                or plan.repeats.get(key)
            ):
                raise ValueError("ambiguous_level")
            top = plan.tops_mm[0]
            lo, hi = top - h, top - t
            parts = _parts(view, seat, e)
            if len(parts) != 1:
                raise ValueError("ambiguous_profile")
            raw = parts[0]
            near = [prisms[int(i)] for i in sorted(tree.query(raw))]
            host, pid = _host(view.key, plan, raw, near, records, top, t)
            slab = elements.get(pid)
            if slab is None or slab.element_class != "slab":
                raise ValueError("missing_plate_mask")
            body = _under_plate(raw, _parts(view, seat, slab))
            row: Row = {
                "plate": records[host.index]["gid"],
                "plate_id": pid,
                "b_mm": w,
                "h_mm": h,
                "slab_t_mm": t,
                "top_mm": top,
                "source_m3": vol,
                "section_check": check,
                "label_pt": e.details["label_pt"],
                "mask_mm2": raw.area,
                "plate_clip_mm2": raw.area - body.area,
            }
            shape, hits = _fit(body, host, near, lo, vol, row)
            if masks is None:
                masks = _Masks(view, seat)
            masks.check(plan, pid, raw, shape, row)
            row.update(
                contacts=sorted({records[i]["gid"] for i in hits}),
                projection_share=shape.area / raw.area,
            )
            result.append(Proposal(view.key, key, lo, hi, shape, row))
        except (ValueError, ShapelyError) as exc:
            refused[key] = str(exc)
    return result, refused


def conflicts(items: list[Proposal]) -> set[int]:
    """Индексы обеих сторон каждого пересечения в одной группе, включая разные виды."""
    tree = STRtree([item.shape for item in items])
    blocked: set[int] = set()
    for i, item in enumerate(items):
        for j in tree.query(item.shape):
            other = items[int(j)]
            if (
                j > i
                and item.z0 < other.z1
                and other.z0 < item.z1
                and item.shape.relate_pattern(other.shape, "2********")
            ):
                blocked.update((i, int(j)))
    return blocked
