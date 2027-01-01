"""Ведомость принятых векторных фасадов (ADR-0082). Вклад развёртки всегда однократный."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from math import fsum
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, PositiveFloat, ValidationError

from app.contracts.cad_facades import FacadeViewRead
from app.contracts.cad_facades_v2 import (
    FacadeBindingRead,
    FacadeBindingStatus,
    FacadeElementKind,
    FacadeElementV2,
    FacadeLegendItemRead,
)
from app.services.cad_facade_area import (
    ZONES,
    Areas,
    Box,
    Coverage,
    ElementArea,
    Polygon,
    Segment,
    area_mm2,
    intersection,
    rectangle,
    segments,
)

WINDOWS_AND_DOORS = ("window", "balcony_door", "entrance_door")


class FacadeParameters(BaseModel):
    """Явные параметры элемента. Координаты осей сетки от левого нижнего угла в мм."""

    model_config = ConfigDict(allow_inf_nan=False)
    reveal_depth_mm: PositiveFloat | None = None
    cells: int | None = Field(default=None, ge=0)
    sash: int | None = Field(default=None, ge=0)
    glazing_system: str | None = None
    spandrel: bool | None = None
    mullions_mm: tuple[float, ...] = ()
    transoms_mm: tuple[float, ...] = ()


@dataclass(frozen=True)
class FacadeObjects:
    revision_id: UUID
    view: FacadeViewRead
    binding: FacadeBindingRead
    legend_items: Sequence[FacadeLegendItemRead] = ()
    reveal_depth_mm: float | None = None
    parameters: Mapping[str, FacadeParameters] = field(default_factory=dict)
    # Дополнительные подтверждённые профили в (u, z), мм, включая внутренние кольца.
    profiles: Mapping[str, Polygon] = field(default_factory=dict)
    silhouette: Polygon | None = None
    global_ids: Mapping[str, str] = field(default_factory=dict)


class FacadeElementQuantity(BaseModel):
    element_id: str
    element_kind: FacadeElementKind
    status: Literal["accepted"] = "accepted"
    global_id: str | None
    system: str
    material_label: str | None
    s_gross_m2: float
    s_deducted_m2: float
    s_net_m2: float
    deducted_element_ids: list[str]
    window_type_key: str | None = None
    pcs: int | None = None
    spandrel: bool | None = None
    l_mullions_m: float | None = None
    l_transoms_m: float | None = None
    l_reveals_m: float | None = None
    l_drip_m: float | None = None
    reveal_depth_mm: float | None = None
    s_reveals_m2: float | None = None
    length_m: float | None = None

    @property
    def system_unknown(self) -> bool:
        return self.system == "unknown" and self.element_kind not in WINDOWS_AND_DOORS


class WindowTotal(BaseModel):
    window_type_key: str
    pcs: int = 0
    m2: float = 0


class CurtainTotal(BaseModel):
    system: str
    spandrel: bool | None
    m2: float = 0
    l_mullions_m: float | None = None
    l_transoms_m: float | None = None


class FacadeViewTakeoff(BaseModel):
    revision_id: UUID
    job_id: UUID
    page_index: int
    view_id: UUID
    view_key: str
    seq: int
    title: str
    axes_label: str
    section: str | None
    group_key: str
    binding_status: FacadeBindingStatus
    status: Literal["accepted"] = "accepted"
    multiplier: Literal[1] = 1
    elements: list[FacadeElementQuantity]
    windows: list[WindowTotal]
    curtain_walls: list[CurtainTotal]
    s_silhouette_m2: float | None
    s_unclassified_m2: float | None
    l_reveals_m: float
    l_drip_m: float
    s_reveals_m2: float | None
    incomplete: bool
    warnings: list[str]


class FacadeTakeoff(BaseModel):
    views: list[FacadeViewTakeoff]
    incomplete: bool
    warnings: list[str]


def window_type_key(width_mm: float, height_mm: float, cells: int | None, sash: int | None) -> str:
    return (
        f"{round(width_mm)}x{round(height_mm)}"
        f"|cells={cells if cells is not None else '?'}|sash={sash if sash is not None else '?'}"
    )


def _depth(
    data: FacadeObjects,
    item: FacadeElementV2,
    area: ElementArea,
    params: FacadeParameters,
    legends: Mapping[str, FacadeLegendItemRead],
    items: Mapping[str, FacadeElementV2],
) -> float | None:
    if params.reveal_depth_mm is not None:
        return params.reveal_depth_mm
    if data.reveal_depth_mm is not None:
        return FacadeParameters(reveal_depth_mm=data.reveal_depth_mm).reveal_depth_mm
    own = legends.get(item.legend_key or "")
    if own and own.reveal_depth_mm is not None:
        return own.reveal_depth_mm
    depths = {
        legend.reveal_depth_mm if (legend := legends.get(items[key].legend_key or "")) else None
        for key in area.hosts
    }
    return depths.pop() if len(depths) == 1 else None


def _opening(
    result: FacadeElementQuantity,
    area: ElementArea,
    item: FacadeElementV2,
    params: FacadeParameters,
    view: FacadeViewRead,
    warnings: set[str],
) -> None:
    x, z, u, v = area.bounds
    result.pcs = int(area.owns_center)
    result.l_reveals_m = (area.vertical(x) + area.vertical(u) + area.horizontal(v)) / 1000
    if result.reveal_depth_mm is None:
        warnings.add("facade_reveal_depth_missing")
    else:
        result.s_reveals_m2 = result.l_reveals_m * result.reveal_depth_mm / 1000
    if item.element_kind == "window":
        result.l_drip_m = area.horizontal(z) / 1000
        matches = [w for w in view.windows if w.bbox == item.bbox]
        cells, sash = params.cells, params.sash
        if len(matches) == 1:
            if cells is None:
                cells = matches[0].cells
            if sash is None:
                sash = matches[0].sash
        result.window_type_key = window_type_key(
            item.width_mm or u - x, item.height_mm or v - z, cells, sash
        )


def _curtain(
    result: FacadeElementQuantity,
    area: ElementArea,
    params: FacadeParameters,
    warnings: set[str],
) -> None:
    x, z, u, v = area.bounds
    if params.glazing_system:
        result.system = params.glazing_system
    elif result.system != "unknown" and result.material_label:
        result.system = result.material_label
    result.spandrel = params.spandrel
    if any(not 0 < d < u - x for d in params.mullions_mm) or any(
        not 0 < d < v - z for d in params.transoms_mm
    ):
        warnings.add("facade_invalid_grid")
        return
    if params.mullions_mm:
        result.l_mullions_m = (
            fsum(area.grid_length(d, vertical=True) for d in sorted(set(params.mullions_mm))) / 1000
        )
    if params.transoms_mm:
        result.l_transoms_m = (
            fsum(area.grid_length(d, vertical=False) for d in sorted(set(params.transoms_mm)))
            / 1000
        )


def _parameters(
    data: FacadeObjects, areas: Areas, warnings: set[str]
) -> dict[str, FacadeParameters]:
    """В ручной привязке инженер может задать параметры в записи плоскости элемента."""
    params: dict[str, FacadeParameters] = {}
    ambiguous: set[str] = set()
    if data.binding.binding_status == "manual":
        for row in data.binding.depth_planes or ():
            key = row.get("element_id")
            if not isinstance(key, str) or key not in areas.elements or key in data.parameters:
                continue
            if not FacadeParameters.model_fields.keys() & row.keys():
                continue
            try:
                value = FacadeParameters.model_validate(row)
            except (ValidationError, OverflowError):
                ambiguous.add(key)
                continue
            if params.setdefault(key, value) != value:
                ambiguous.add(key)
    if ambiguous:
        warnings.add("facade_invalid_parameters")
        for key in ambiguous:
            params.pop(key, None)
    params.update(data.parameters)
    return params


def _quantities(
    data: FacadeObjects,
    items: Mapping[str, FacadeElementV2],
    areas: Areas,
    warnings: set[str],
) -> list[FacadeElementQuantity]:
    legends = {
        legend.legend_key: legend
        for legend in data.legend_items
        if legend.status == "accepted"
        and legend.job_id == data.view.job_id
        and legend.revision_id == data.revision_id
    }
    results = []
    parameters = _parameters(data, areas, warnings)
    for key, area in sorted(areas.elements.items()):
        if area.gross <= 0:
            continue
        item = items[key]
        kind = item.element_kind
        legend = legends.get(item.legend_key or "")
        system = item.system
        material = item.material_label
        if legend and item.source_kind != "manual_override":
            if system != "unknown" and legend.system != "unknown":
                system = legend.system
            material = legend.material_label or material
        result = FacadeElementQuantity(
            element_id=key,
            element_kind=kind,
            system=system,
            material_label=material,
            global_id=data.global_ids.get(key),
            s_gross_m2=area.gross / 1e6,
            s_deducted_m2=area.deducted / 1e6,
            s_net_m2=(area.gross - area.deducted) / 1e6,
            deducted_element_ids=sorted(area.cuts),
        )
        params = parameters.get(key, FacadeParameters())
        if kind in WINDOWS_AND_DOORS:
            result.reveal_depth_mm = _depth(data, item, area, params, legends, items)
            _opening(result, area, item, params, data.view, warnings)
        elif kind == "curtain_wall":
            _curtain(result, area, params, warnings)
        elif kind not in ZONES:
            # Только видимая полоса парапета, без завода кровельного ковра.
            result.length_m = area.width / 1000
        if result.system_unknown:
            warnings.add("facade_system_unknown")
        results.append(result)
    return results


def _outside(profile: Polygon, ref: Segment, coverage: Coverage) -> bool:
    """Остаток профиля после объединения привязок здания в координатах `ref`."""
    bounds = profile.bounds
    cuts: set[Box] = set()
    for other in coverage.occupied:
        if other.box[1] >= bounds[3] or other.box[3] <= bounds[1]:
            continue
        projected = ref.project(other, bounds[0], bounds[2])
        if projected and (part := intersection(bounds, projected)):
            cuts.add(part)
    return area_mm2([profile], [rectangle(*box) for box in cuts]) > 1e-6


def _view(
    data: FacadeObjects,
    spans: list[Segment],
    pieces: list[tuple[Segment, Box]],
    coverage: Coverage,
    warnings: set[str],
) -> FacadeViewTakeoff | None:
    view, binding = data.view, data.binding
    assert binding.group_key
    items = {e.element_id: e for e in view.elements_v2 if e.status == "accepted"}
    profiles = {
        key: poly
        for key, item in items.items()
        if (poly := data.profiles.get(key) or spans[0].profile(item))
    }
    full_area = {key: area_mm2([poly]) for key, poly in profiles.items()}
    areas = Areas()
    for segment, box in pieces:
        areas.integrate(
            binding, segment, box, items, warnings, data.profiles, data.silhouette, ref=spans[0]
        )
    for element_id, full in full_area.items():
        part = areas.elements.get(element_id)
        gross = part.gross if part else 0
        if full > gross + 1e-6 and _outside(profiles[element_id], spans[0], coverage):
            warnings.add("facade_element_outside_binding")
            break
    if not pieces:
        return None
    if binding.binding_status == "weak":
        warnings.add("facade_binding_weak")
    elements = _quantities(data, items, areas, warnings)
    if areas.silhouette and areas.unclassified > 0.01 * areas.silhouette + 1e-7:
        warnings.add("facade_area_unclassified")
    windows: dict[str, WindowTotal] = {}
    curtains: dict[tuple[str, bool | None], CurtainTotal] = {}
    for e in elements:
        if key := e.window_type_key:
            win = windows.setdefault(key, WindowTotal(window_type_key=key))
            win.pcs += e.pcs or 0
            win.m2 += e.s_net_m2
        if e.element_kind == "curtain_wall":
            wall = curtains.setdefault(
                (e.system, e.spandrel), CurtainTotal(system=e.system, spandrel=e.spandrel)
            )
            wall.m2 += e.s_net_m2
            if e.l_mullions_m is not None:
                wall.l_mullions_m = (wall.l_mullions_m or 0) + e.l_mullions_m
            if e.l_transoms_m is not None:
                wall.l_transoms_m = (wall.l_transoms_m or 0) + e.l_transoms_m
    reveals = [e.s_reveals_m2 for e in elements if e.l_reveals_m is not None]
    return FacadeViewTakeoff(
        revision_id=data.revision_id,
        job_id=view.job_id,
        page_index=view.page_index,
        view_id=view.id,
        view_key=view.view_key,
        seq=view.seq,
        title=view.title,
        axes_label="–".join(a for a in (view.axis_from, view.axis_to) if a),
        section=view.section,
        group_key=binding.group_key,
        binding_status=binding.binding_status,
        elements=elements,
        windows=list(windows.values()),
        curtain_walls=list(curtains.values()),
        s_silhouette_m2=None if areas.silhouette is None else areas.silhouette / 1e6,
        s_unclassified_m2=None if areas.silhouette is None else areas.unclassified / 1e6,
        l_reveals_m=fsum(e.l_reveals_m or 0 for e in elements),
        l_drip_m=fsum(e.l_drip_m or 0 for e in elements),
        s_reveals_m2=None
        if not reveals or None in reveals
        else fsum(value for value in reveals if value is not None),
        incomplete=bool(warnings),
        warnings=sorted(warnings),
    )


def build_takeoff(sources: Sequence[FacadeObjects]) -> FacadeTakeoff:
    """Сначала защищаем ручные решения. Порядок выдачи строк БД на итог не влияет."""
    groups: dict[str, Coverage] = {}
    warnings: set[str] = set()
    ordered = sorted(
        sources,
        key=lambda s: (
            s.binding.binding_status != "manual",
            s.binding.binding_status != "linked",
            s.view.id,
        ),
    )
    # Сначала распределяем участки, чтобы при проверке полноты видеть и последующие виды.
    ready = []
    for data in ordered:
        view, binding = data.view, data.binding
        if view.status != "accepted" or view.body != "vector":
            continue
        if (
            not binding.group_key
            or binding.facade_view_id != view.id
            or binding.binding_status not in ("linked", "manual", "weak")
        ):
            warnings.add(f"facade_binding_{binding.binding_status}")
            continue
        local: set[str] = set()
        coverage = groups.setdefault(binding.group_key, Coverage())
        spans = list(segments(binding, local))
        if spans:
            ready.append((data, spans, list(coverage.claim(spans)), coverage, local))
        else:
            warnings.update(local)
    views = []
    for data, spans, pieces, coverage, local in ready:
        if result := _view(data, spans, pieces, coverage, local):
            views.append(result)
        warnings.update(local)
    return FacadeTakeoff(views=views, incomplete=bool(warnings), warnings=sorted(warnings))
