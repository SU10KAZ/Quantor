"""Принятая оболочка по привязкам фасадов и её запись в IFC4 RV 1.2 (ADR-0082)."""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass, replace
from functools import cache, cached_property, partial
from itertools import pairwise
from typing import Literal, NamedTuple
from uuid import UUID

from pydantic import ValidationError

from app.contracts.cad_facades import FacadeViewRead
from app.contracts.cad_facades_v2 import FacadeBindingRead, FacadeElementV2, FacadeLegendItemRead
from app.services import cad_facades_ifc_geom as geom
from app.services import model_ifc as ifc
from app.services.cad_underground_geometry import Cut, clip_ring
from app.services.ifc_step import StepWriter, real
from app.services.model_ifc import IfcClass, ModelSolid, Point, Ring

CLASSES = {
    "curtain_wall": IfcClass("IFCCURTAINWALL", ".NOTDEFINED.", "Витраж"),
    "mullion": IfcClass("IFCMEMBER", ".MULLION.", "Импост"),
    # В IfcMemberTypeEnum IFC4 нет TRANSOM, его указываем в ObjectType.
    "TRANSOM": IfcClass("IFCMEMBER", ".USERDEFINED.", "Ригель"),
    "pane": IfcClass("IFCPLATE", ".CURTAIN_PANEL.", "Стеклопакет"),
    "window": IfcClass("IFCWINDOW", ".WINDOW.", "Окно"),
    "opening": IfcClass("IFCOPENINGELEMENT", ".OPENING.", "Проём"),
    "cladding_zone": IfcClass("IFCCOVERING", ".CLADDING.", "Облицовка"),
    "plinth": IfcClass("IFCCOVERING", ".CLADDING.", "Цоколь"),
    "belt_course": IfcClass("IFCCOVERING", ".MOLDING.", "Пояс"),
    "cornice": IfcClass("IFCCOVERING", ".MOLDING.", "Карниз"),
    "parapet": IfcClass("IFCCOVERING", ".CLADDING.", "Парапет"),
    "balcony": IfcClass("IFCRAILING", ".GUARDRAIL.", "Ограждение балкона"),
    "loggia": IfcClass("IFCRAILING", ".GUARDRAIL.", "Ограждение лоджии"),
    "awning": IfcClass("IFCSHADINGDEVICE", ".AWNING.", "Навес"),
    "shading_device": IfcClass("IFCSHADINGDEVICE", ".USERDEFINED.", "Солнцезащита"),
}
PALETTE = {
    "brick": (0.68, 0.35, 0.24),
    "nvf": (0.65, 0.69, 0.73),
    "stone": (0.7, 0.65, 0.57),
    "sftk": (0.9, 0.84, 0.72),
    "stucco": (0.95, 0.93, 0.87),
    "panel": (0.76, 0.79, 0.8),
    "metal_cassette": (0.39, 0.43, 0.48),
    "glass": (0.46, 0.76, 0.9),
    "unknown": (0.7, 0.7, 0.7),
}
GLAZING = ("window", "curtain_wall", "pane")
OPENINGS = ("window", "curtain_wall", "balcony_door", "entrance_door")


@dataclass(frozen=True, slots=True)
class FacadeDetail:
    """Подтверждённые детали. Границы полос сетки в мм от левого нижнего угла."""

    mullions: tuple[Point, ...] = ()
    transoms: tuple[Point, ...] = ()
    shading: Literal["awning", "shading_device"] | None = None
    thickness_mm: float | None = None
    host_key: str | None = None
    complete: bool = True


@dataclass(frozen=True)
class FacadePanelSolid:
    """Профиль (u, z) в мм. Высоты абсолютные, начало u задано в плане здания."""

    view: FacadeViewRead
    binding: FacadeBindingRead
    element: FacadeElementV2
    storeys: tuple[int, ...]
    origin_mm: complex
    n_dir: complex
    shell: Ring
    holes: Sequence[Ring] = ()
    plane_depth_mm: float = 0
    detail: FacadeDetail = FacadeDetail()
    has_host_wall: bool = False
    document_key: str = "unversioned"

    def __post_init__(self) -> None:
        if not self.storeys or not math.isclose(abs(self.n_dir), 1.0):
            raise ValueError("Не определены этажи или нормаль фасада")
        values = abs(self.origin_mm), self.plane_depth_mm, self.depth_mm
        if not all(map(math.isfinite, values)) or self.depth_mm < 1:
            raise ValueError("Недопустимое положение или толщина фасада")

    @property
    def u_dir(self) -> complex:
        return 1j * self.n_dir

    @property
    def key(self) -> tuple[str, str, str]:
        return self.document_key, self.view.view_key, self.element.element_id

    @cached_property
    def prepared(self) -> tuple[geom.Prepared, list[geom.Prepared]]:
        """План и писатель используют одну проверку всей сборки до первой записи."""
        key, depth = self.element.element_id, self.depth_mm
        main = geom.prepare(ModelSolid(key, self.kind, self.shell, 0, depth, self.holes))
        parts = [
            geom.prepare(ModelSolid(f"{key}/{kind}/{i}", kind, ring, 0, depth))
            for i, (kind, ring) in enumerate(_parts(self))
        ]
        return main, parts

    @property
    def kind(self) -> str:
        return self.detail.shading or self.element.element_kind

    @property
    def depth_mm(self) -> float:
        depth = self.detail.thickness_mm
        return depth if depth is not None else (20 if self.kind in GLAZING else 50)

    @property
    def accepted(self) -> bool:
        return (
            self.view.status == self.element.status == "accepted"
            and self.view.body == "vector"
            and self.binding.facade_view_id == self.view.id
            and self.binding.binding_status in ("linked", "manual")
            and self.element.element_kind in CLASSES
        )


class FacadeSkip(NamedTuple):
    group_key: str
    element_id: str
    reason: str


class FacadePanels(list[FacadePanelSolid]):
    """Список панелей вместе с отказами для ModelPlan, даже когда список пуст."""

    def __init__(self) -> None:
        super().__init__()
        self.skipped: list[FacadeSkip] = []

    @classmethod
    def combine(cls, *views: FacadePanels) -> FacadePanels:
        """Объединить виды для одного плана, сохранив отказы даже от пустых видов."""
        result = cls()
        for view in views:
            result.extend(view)
            result.skipped.extend(view.skipped)
        return result


def build_facade_panels(
    view: FacadeViewRead,
    binding: FacadeBindingRead,
    *,
    revision_id: UUID | str | None = None,
    legend_items: Sequence[FacadeLegendItemRead] = (),
    details: Mapping[str, FacadeDetail] | None = None,
) -> FacadePanels:
    """Двери вычитаются из отделки. Для нескольких PDF нужна ревизия каждого вида."""
    result = FacadePanels()
    if view.status != "accepted" or view.body != "vector" or binding.facade_view_id != view.id:
        return result
    group = binding.group_key
    if not group or binding.binding_status not in ("linked", "manual"):
        return result
    document = str(revision_id) if revision_id is not None else "unversioned"
    segments = []
    covered = binding.covered_edge_ids
    for index, row in enumerate(binding.segments or ()):
        if covered is not None and row.get("edge_id") not in covered:
            continue
        try:
            segments.append(geom.Segment.model_validate(row))
        except (ValidationError, OverflowError):
            key = f"{document}/{view.view_key}/segment/{index}"
            result.skipped.append(FacadeSkip(group, key, "facade_invalid_segment"))
    accepted = (e for e in view.elements_v2 if e.status == "accepted")
    items = sorted(accepted, key=lambda e: e.element_id)
    legends = {
        i.legend_key: i for i in legend_items if i.job_id == view.job_id and i.status == "accepted"
    }
    openings = [op for op in items if op.element_kind in OPENINGS]
    openings.extend(
        op for op in view.elements_v2 if op.status == "candidate" and op.element_kind in OPENINGS
    )
    for e in items:
        if e.element_kind not in CLASSES:
            continue
        matches = []
        reason = "facade_missing_profile" if segments else "facade_no_segment"
        for segment in segments:
            if not (shell := geom.profile(e, segment)):
                continue
            x, z, right, top = geom.bounds(shell)
            if not segment.c0_mm - 1e-6 <= x < right <= segment.c1_mm + 1e-6:
                if reason == "facade_missing_profile":
                    reason = "facade_outside_edge"
                continue
            reason = "facade_outside_storeys"
            if top > segment.z_bottom_mm and (segment.z_top_mm is None or z < segment.z_top_mm):
                matches.append(segment)
        if not matches:
            result.skipped.append(FacadeSkip(group, e.element_id, reason))
            continue
        matches.sort(key=lambda row: row.z_bottom_mm)
        s = matches[0]
        shell = geom.profile(e, s)
        x, z, right, top = geom.bounds(shell)
        if len({m.edge_id for m in matches}) != 1 or any(
            m.z_top_mm != n.z_bottom_mm for m, n in pairwise(matches)
        ):
            result.skipped.append(FacadeSkip(group, e.element_id, "facade_discontinuous_edge"))
            continue
        last = matches[-1].z_top_mm
        if z < s.z_bottom_mm or (last is not None and last < top):
            result.skipped.append(FacadeSkip(group, e.element_id, "facade_outside_storeys"))
            continue
        planes = [d for d in binding.depth_planes or () if d.get("base_z_mm") == s.z_bottom_mm]
        base = next(
            (d for d in planes if isinstance(ids := d.get("edge_ids"), list) and s.edge_id in ids),
            {},
        )
        edge = [d for d in planes if d.get("edge_id") == s.edge_id]
        panes = [d for d in edge if d.get("element_id") == e.element_id]
        if len(panes) > 1:
            result.skipped.append(FacadeSkip(group, e.element_id, "facade_ambiguous_depth"))
            continue
        pane = panes[0] if panes else {}
        wall_depth = base.get("plane_depth_mm", 0)
        depth = pane.get("plane_depth_mm", wall_depth)
        if (
            not isinstance(depth, (float, int))
            or not isinstance(wall_depth, (float, int))
            or not math.isfinite(depth - wall_depth)
        ):
            result.skipped.append(FacadeSkip(group, e.element_id, "facade_invalid_depth"))
            continue
        normal, sign = complex(*s.normal), s.sign
        origin = complex(*s.start_mm) - s.c0_mm * s.direction + (depth - wall_depth) * normal
        detail = (details or {}).get(e.element_id, FacadeDetail())
        holes: list[Ring] = []
        if CLASSES[e.element_kind].entity == "IFCCOVERING" and not detail.shading:
            item = legends.get(e.legend_key or "")
            if item and detail.thickness_mm is None:
                detail = replace(detail, thickness_mm=item.finish_thickness_mm)
            holes, complete = geom.cutouts(shell, openings, s)
            if not complete:
                detail = replace(detail, complete=False)
        # При обратном обходе меняем знак u и в профиле, чтобы не отразить проёмы.
        if sign < 0 and detail.mullions:
            bands = tuple((right - x - b, right - x - a) for a, b in detail.mullions)
            detail = replace(detail, mullions=bands)
        levels = tuple(m.z_bottom_mm for m in matches)
        contour = [(sign * u, h) for u, h in shell]
        voids = [[(sign * u, h) for u, h in ring] for ring in holes]
        host = pane.get("has_host_wall") is True
        try:
            panel = FacadePanelSolid(
                view,
                binding,
                e,
                levels,
                origin,
                normal,
                contour,
                voids,
                depth,
                detail,
                host,
                document,
            )
        except ValueError:
            result.skipped.append(FacadeSkip(group, e.element_id, "facade_invalid_thickness"))
            continue
        result.append(panel)
    return result


def _parts(panel: FacadePanelSolid) -> Iterator[tuple[str, Ring]]:
    detail = panel.detail
    if panel.kind != "curtain_wall" or not (detail.mullions or detail.transoms):
        return
    x, z, r, t = geom.bounds(panel.shell)
    if panel.holes or set(panel.shell) != set(geom.rect(x, z, r, t)):
        raise ValueError("Для сетки витража нужен прямоугольный профиль")
    for left, right, vertical in geom.strips(x, r, detail.mullions):
        if vertical:
            yield "mullion", geom.rect(left, z, right, t)
        else:
            for bottom, top, horizontal in geom.strips(z, t, detail.transoms):
                yield "TRANSOM" if horizontal else "pane", geom.rect(left, bottom, right, top)


def _host(
    panel: FacadePanelSolid, products: Mapping[str, ifc._WrittenProduct]
) -> tuple[str, float, float] | None:
    """Сквозной вырез в единственной записанной стене, на всю её глубину."""
    x, z, r, t = geom.bounds(panel.shell)
    found = []
    for key, (wall, ref) in products.items():
        if panel.detail.host_key and key != panel.detail.host_key:
            continue
        if wall.kind not in ("masonry", "monolith_wall", "frame_partition"):
            continue
        if wall.z_bottom > z or wall.z_top < t or wall.holes or wall.report_shape_volume:
            continue
        local = [(complex(*p) - panel.origin_mm) / panel.u_dir for p in wall.shell]
        # В локальном плане положительная глубина направлена вправо от u.
        strip = clip_ring(
            [(q.real, -q.imag) for q in local], [Cut((x, 1), (x, 0), 1), Cut((r, 0), (r, 1), 1)]
        )
        if strip:
            _, lo, _, hi = geom.bounds(strip)
            required = 0.9 * (r - x) * (hi - lo)
            if lo <= 0 <= hi and hi - lo >= 1 and abs(ifc._signed_area(strip)) >= required:
                found.append((ref, lo, hi - lo))
    return found[0] if len(found) == 1 else None


def _style(step: StepWriter, kind: str, system: str) -> str:
    key = "glass" if kind in GLAZING else system
    r, g, b = PALETTE[key]
    color = step.add(f"IFCCOLOURRGB($,{r},{g},{b})")
    shade = step.add(f"IFCSURFACESTYLESHADING({color},{0.65 if key == 'glass' else 0.0})")
    return step.add(f"IFCSURFACESTYLE('{key}',.BOTH.,({shade}))")


def _properties(
    step: StepWriter,
    ref: str,
    gid: Callable[..., str],
    p: FacadePanelSolid,
    solid: ModelSolid,
    volume: float,
) -> None:
    e, v = p.element, p.view
    assumed = p.detail.thickness_mm is None
    source: dict[str, object] = {
        "Таблица классов": "quantor.ifc_classes.v2",
        "Источник": e.source_kind,
        "Статус": e.status,
        "Лист": v.title,
        "Страница PDF": str(v.page_index + 1),
        "Вид": v.view_key,
        "Оси": "–".join(i for i in (v.axis_from, v.axis_to) if i),
        "Элемент": e.element_id,
    }
    ifc._property_set(step, ref, gid("source"), gid("source-rel"), "Quantor_Source", source)
    facade: dict[str, object] = {
        "Система облицовки": e.system,
        "Материал": e.material_label or "",
        "Код легенды": e.legend_key or "",
        "Плоскость глубины (мм)": p.plane_depth_mm,
        "Покрытые этажи": [f"z{z}" for z in p.storeys],
        "Привязка к 3D": p.binding.binding_status,
        "Толщина принята условно для 3D": assumed,
    }
    ifc._property_set(step, ref, gid("facade"), gid("facade-rel"), "Quantor_Facade", facade)
    x, z, r, t = geom.bounds(solid.shell)
    length = t - z if solid.kind == "mullion" else r - x
    unit = step.add("IFCSIUNIT(*,.AREAUNIT.,$,.SQUARE_METRE.)")
    gross = abs(ifc._signed_area(solid.shell)) / 1e6
    quantities = [
        step.add(f"IFCQUANTITYAREA('GrossArea',$,{unit},{gross:.9f},$)"),
        step.add(f"IFCQUANTITYLENGTH('Length',$,$,{real(length)},$)"),
    ]
    if p.detail.complete:
        net = volume * 1000 / round(p.depth_mm, 3)
        quantities.append(step.add(f"IFCQUANTITYAREA('NetArea',$,{unit},{net:.9f},$)"))
    if not assumed and p.detail.complete and solid.kind == p.kind:
        cubic = step.add("IFCSIUNIT(*,.VOLUMEUNIT.,$,.CUBIC_METRE.)")
        quantities.append(step.add(f"IFCQUANTITYVOLUME('NetVolume',$,{cubic},{volume:.12f},$)"))
    group = step.add(
        f"IFCELEMENTQUANTITY({gid('qto')},$,'Quantor_Geometry',$,$,({','.join(quantities)}))"
    )
    step.add(f"IFCRELDEFINESBYPROPERTIES({gid('qto-rel')},$,$,$,({ref}),{group})")


def write_facades(
    step: StepWriter,
    guid: Callable[..., str],
    group_key: str,
    storey: ifc.ModelStorey,
    storey_place: str,
    body: str,
    up: str,
    products: Mapping[str, ifc._WrittenProduct],
    written: Counter[str],
    skipped: list[tuple[str, str]],
) -> list[str]:
    def ids(p: FacadePanelSolid, key: str) -> Callable[..., str]:
        doc, view, _ = p.key
        return partial(guid, "building", group_key, "facade", doc, view, "el", key)

    def write(
        p: FacadePanelSolid,
        prepared: geom.Prepared,
        *,
        assembly: bool = False,
        offset: float = 0,
    ) -> str:
        solid, geo = prepared
        kind = solid.kind
        gid = ids(p, solid.key)
        place = step.placement(0, storey_place)
        shape = "$"
        if not assembly:
            pos = p.origin_mm + offset * p.n_dir
            z = real(-storey.elevation_mm)
            point = step.add(f"IFCCARTESIANPOINT(({real(pos.real)},{real(pos.imag)},{z}))")
            n, u = p.n_dir, p.u_dir
            axis = step.add(f"IFCDIRECTION(({n.real:.12f},{n.imag:.12f},0.))")
            xdir = step.add(f"IFCDIRECTION(({u.real:.12f},{u.imag:.12f},0.))")
            frame = step.add(f"IFCAXIS2PLACEMENT3D({point},{axis},{xdir})")
            style = None if kind == "opening" else style_for(kind, p.element.system)
            shape = ifc._product_shape(step, geo.profiles, body, frame, up, geo.depth, style)
        ref = ifc._product(step, solid, CLASSES[kind], gid(), place, shape)
        written[kind] += 1
        if kind != "opening":
            _properties(step, ref, gid, p, solid, geo.volume)
        return ref

    style_for = cache(partial(_style, step))
    contained = []
    for panel in sorted(storey.facades, key=lambda p: p.key):
        if not panel.accepted or panel.binding.group_key != group_key:
            continue
        doc, view, key = panel.key
        relation = ids(panel, key)
        opening = None
        try:
            main, parts = panel.prepared
            linked = panel.has_host_wall or panel.detail.host_key
            if panel.kind == "window" and linked and (host := _host(panel, products)):
                wall, lo, depth = host
                solid = ModelSolid(key + "/opening", "opening", panel.shell, 0, depth)
                opening = geom.prepare(solid)
        except geom.FacadeGeometryError as error:
            skipped.append((f"{group_key} / {doc} / {view} / {key}", str(error)))
            continue
        ref = write(panel, main, assembly=bool(parts))
        contained.append(ref)
        if parts:
            refs = [write(panel, part) for part in parts]
            step.add(f"IFCRELAGGREGATES({relation('parts')},$,$,$,{ref},({','.join(refs)}))")
        if opening is not None:
            cut = write(panel, opening, offset=lo)
            step.add(f"IFCRELVOIDSELEMENT({relation('voids')},$,$,$,{wall},{cut})")
            step.add(f"IFCRELFILLSELEMENT({relation('fills')},$,$,$,{cut},{ref})")
    return contained
