"""Результат ядра -> модель здания портала (`app.services.model_ifc`), всё в мм."""

from __future__ import annotations

from collections import defaultdict
from math import isfinite
from pathlib import Path
from typing import TYPE_CHECKING, Final

from tools.ifc_bridge.contracts import SectionContext
from tools.ifc_core.contracts import BuildResult, ResolvedElement
from tools.ifc_core.ifc_io import write_assumptions_draft_ifc

if TYPE_CHECKING:
    from app.services.model_ifc import ModelBuilding, ModelSolid

_GUID_LENGTH: Final = 22
# 128 бит в 22 знаках по 6 бит: старшему знаку остаётся только 2 бита.
_GUID_FIRST_CHARS: Final = "0123"

_Ring = tuple[tuple[float, float], ...]


def _shifted(ring: _Ring, ctx: SectionContext) -> _Ring:
    return tuple((x + ctx.offset_x_mm, y + ctx.offset_y_mm) for x, y in ring)


def _solid(el: ResolvedElement, ctx: SectionContext) -> ModelSolid:
    from app.services.model_ifc import ModelSolid

    profiles = tuple(
        (_shifted(p.outer, ctx), tuple(_shifted(h, ctx) for h in p.holes))
        for p in (el.plan_polygon_mm, *el.extra_polygons)
    )
    z_bottom = el.bottom_mm + ctx.offset_z_mm
    z_top = el.top_mm + ctx.offset_z_mm
    rings = (ring for outer, voids in profiles for ring in (outer, *voids))
    if not all(map(isfinite, (z_bottom, z_top))) or not all(
        isfinite(x) and isfinite(y) for ring in rings for x, y in ring
    ):
        raise ValueError(f"non_finite_coordinates:{el.element_key}")
    if z_top <= z_bottom:
        raise ValueError(f"invalid_elevations:{el.element_key}")
    shell, holes = profiles[0]
    return ModelSolid(
        key=el.element_key,
        kind=el.kind,
        shell=shell,
        z_bottom=z_bottom,
        z_top=z_top,
        holes=holes,
        extra_profiles=profiles[1:],
        props={"Марка": el.mark, "Источник": ", ".join(el.evidence_ids)},
        global_id=el.global_id,
    )


def to_model_building(
    build: BuildResult,
    *,
    ctx: SectionContext,
    assumptions_draft_path: Path | None = None,
) -> ModelBuilding:
    """Перевести построенные элементы в здание; очередь ручного разбора не входит.

    Отметки именованных этажей ядро не хранит: берётся низ самого нижнего тела этажа.
    На координаты тел она не влияет, `z_bottom` и `z_top` отсчитываются от здания.
    """
    # Внутри функции: пакет нужен и воркеру, в окружении которого портала нет.
    from app.services.ifc_step import IFC_GUID_CHARS
    from app.services.model_ifc import CLASS_MAP, ModelBuilding, ModelStorey

    keys: set[str] = set()
    global_ids: set[str] = set()
    groups: defaultdict[str, list[ModelSolid]] = defaultdict(list)
    for el in build.elements:
        if el.has_skill_assumption:
            continue
        if el.kind not in CLASS_MAP:
            raise ValueError(f"unsupported_kind:{el.kind}")
        if (
            len(el.global_id) != _GUID_LENGTH
            or el.global_id[0] not in _GUID_FIRST_CHARS
            or not set(el.global_id) <= set(IFC_GUID_CHARS)
        ):
            raise ValueError(f"invalid_global_id:{el.global_id}")
        if el.global_id in global_ids:
            raise ValueError(f"duplicate_global_id:{el.global_id}")
        if el.element_key in keys:
            raise ValueError(f"duplicate_element_key:{el.element_key}")
        global_ids.add(el.global_id)
        keys.add(el.element_key)
        groups[el.storey or ctx.default_storey_key].append(_solid(el, ctx))

    storeys: list[ModelStorey] = []
    for key, solids in groups.items():
        is_default = key == ctx.default_storey_key
        storeys.append(
            ModelStorey(
                key=key,
                label=ctx.default_storey_label if is_default else key,
                elevation_mm=(
                    ctx.default_storey_elevation_mm
                    if is_default
                    else min(solid.z_bottom for solid in solids)
                ),
                solids=tuple(solids),
            )
        )
    storeys.sort(key=lambda storey: (storey.elevation_mm, storey.key))
    if assumptions_draft_path is not None and build.skill_assumption_count:
        write_assumptions_draft_ifc(
            build.elements,
            assumptions_draft_path,
            accepted_path=Path(build.ifc_path) if build.ifc_path else None,
            offset_mm=(ctx.offset_x_mm, ctx.offset_y_mm, ctx.offset_z_mm),
        )
    return ModelBuilding(
        key=ctx.building_key, label=ctx.building_label, storeys=tuple(storeys)
    )
