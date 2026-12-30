"""Локальная сверка плит двух ревизий. В JSON выходят только псевдоним и метрики."""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from hashlib import file_digest
from pathlib import Path
from time import perf_counter
from typing import TYPE_CHECKING
from uuid import NAMESPACE_URL, uuid5

from tools.ifc_bridge import SectionContext, to_model_building
from tools.ifc_bridge.pilot import PilotCase
from tools.ifc_core import (
    BuildResult,
    CliResolverAdapter,
    CorePipeline,
    DeterministicResolver,
    ElementCandidate,
    ElevationCandidate,
    EvidenceRef,
    ExtractedSheet,
    IfcOpenShellVerifier,
    Polygon2D,
    ResolvedElement,
    ResolverAdapter,
    SlabSpec,
    stable_global_id,
)
from tools.ifc_core.ifc_io import Ring, _mesh_metrics
from tools.ifc_core.moscow_profile import MoscowProfileReport, check_moscow_ifc

if TYPE_CHECKING:
    from ifcopenshell import entity_instance
    from ifcopenshell.util.placement import MatrixType

_DELTA_MM = 20
_Z_TOL_MM = 1e-3
_STUB = (sys.executable, "-m", "tools.ifc_bridge.resolver_cli", "--backend", "stub")


@dataclass(frozen=True, slots=True)
class ExtractedSlabInfo:
    spec: SlabSpec
    ref_volume_m3: float
    kind: str


@dataclass(frozen=True, slots=True)
class SectionBenchmarkReport:
    section_alias: str
    slab_count: int
    before_moscow_ok: bool
    before_disallowed_entities: tuple[str, ...]
    after_moscow_ok: bool
    after_disallowed_entities: tuple[str, ...]
    after_schema_issues_count: int
    volume_max_rel_err_pct: float
    volume_section_rel_err_pct: float
    false_bodies: int
    global_id_stability_r1_r2: float
    modified_delta_detected: bool
    mode_a_complete: bool
    mode_b_complete: bool
    elapsed_s: float

    def to_json(self) -> str:
        return json.dumps(asdict(self), allow_nan=False, sort_keys=True)


def _unsupported(repr_type: str) -> ValueError:
    return ValueError(f"unsupported_slab_representation:{repr_type}")


def _points(curve: object) -> Ring:
    """Для индексированной кривой порядок задают сегменты, а не список точек."""
    from ifcopenshell import entity_instance

    if not isinstance(curve, entity_instance):
        raise _unsupported("missing_curve")
    if curve.is_a("IfcPolyline"):
        coords = tuple(point.Coordinates for point in curve.Points or ())
    elif curve.is_a("IfcIndexedPolyCurve") and curve.Points:
        coords = curve.Points.CoordList or ()
        if curve.Segments:
            indices: list[int] = []
            for segment in curve.Segments:
                if not segment.is_a("IfcLineIndex"):
                    raise _unsupported(segment.is_a())
                line: tuple[int, ...] = segment.wrappedValue
                if len(line) < 2 or (indices and indices[-1] != line[0]):
                    raise _unsupported("IfcLineIndex")
                indices.extend(line[1:] if indices else line)
            if min(indices) < 1 or max(indices) > len(coords):
                raise _unsupported("IfcLineIndex")
            coords = tuple(coords[i - 1] for i in indices)
    else:
        raise _unsupported(curve.is_a())
    if any(not point or len(point) != 2 for point in coords):
        raise _unsupported("invalid_profile_point")
    ring = tuple((float(x), float(y)) for x, y in coords)
    if len(set(ring)) < 3:
        raise _unsupported("degenerate_curve")
    return ring[:-1] if ring[0] == ring[-1] else ring


@dataclass(frozen=True, slots=True)
class _Extrusion:
    outer: Ring
    holes: tuple[Ring, ...]
    bottom: float
    top: float


def _extrusions(product: object, mm: float) -> tuple[_Extrusion, ...]:
    """Все тела в мм. У проёма собственная цепочка размещений."""
    from ifcopenshell import entity_instance
    from ifcopenshell.util.placement import get_local_placement

    if not isinstance(product, entity_instance) or not product.Representation:
        raise _unsupported("missing_representation")
    bodies = [
        rep
        for rep in product.Representation.Representations or ()
        if rep.RepresentationIdentifier == "Body"
    ]
    if len(bodies) != 1:
        raise _unsupported("missing_body" if not bodies else "multiple_bodies")
    body = bodies[0]
    items = body.Items
    if not items or any(
        not item or item.is_a() != "IfcExtrudedAreaSolid" for item in items
    ):
        raise _unsupported(body.RepresentationType or "unknown")
    placement = get_local_placement(product.ObjectPlacement)
    return tuple(_placed_extrusion(item, placement, mm) for item in items)


def _placed_extrusion(
    solid: entity_instance, placement: MatrixType, mm: float
) -> _Extrusion:
    from ifcopenshell.util.placement import get_axis2placement

    profile = solid.SweptArea
    if not profile or not profile.is_a("IfcArbitraryClosedProfileDef"):
        raise _unsupported(profile.is_a() if profile else "missing_profile")

    matrix = placement
    if solid.Position:
        matrix = matrix @ get_axis2placement(solid.Position)
    direction = matrix[:3, :3] @ solid.ExtrudedDirection.DirectionRatios
    if (
        not math.isclose(abs(matrix[2, 2]), 1.0, abs_tol=1e-9)
        or math.hypot(*direction[:2]) > 1e-9 * abs(direction[2])
        or not direction[2]
    ):
        raise _unsupported("non_vertical_extrusion")

    def world_ring(curve: entity_instance) -> Ring:
        points = []
        for x, y in _points(curve):
            a, b, _, _ = matrix @ (x, y, 0.0, 1.0)
            points.append((float(a) * mm, float(b) * mm))
        return tuple(points)

    start = float(matrix[2, 3]) * mm
    end = start + math.copysign(solid.Depth * mm, direction[2])
    return _Extrusion(
        world_ring(profile.OuterCurve),
        tuple(world_ring(c) for c in getattr(profile, "InnerCurves", ())),
        min(start, end),
        max(start, end),
    )


def _same_z(values: Sequence[float]) -> bool:
    return max(values) <= min(values) + _Z_TOL_MM


def _stepped_parts(
    slab: entity_instance,
    items: tuple[_Extrusion, ...],
    kind: str,
    mesh_volume_m3: float,
) -> list[ExtractedSlabInfo]:
    """Разделить уступы по телам и сверить суммарный объём с исходной сеткой."""
    parts: list[ExtractedSlabInfo] = []
    for idx, item in enumerate(items):
        key = f"{slab.is_a()}:{slab.GlobalId}#part-{idx}"
        spec = SlabSpec(
            element_key=key,
            global_id=stable_global_id(key),
            mark=f"slab-{slab.id()}-part-{idx}",
            outer_mm=item.outer,
            holes_mm=item.holes,
            bottom_mm=item.bottom,
            top_mm=item.top,
        )
        volume = spec.volume_m3
        if not math.isfinite(volume) or volume <= 0:
            raise _unsupported("invalid_part_volume")
        parts.append(ExtractedSlabInfo(spec, volume, kind))
    total = math.fsum(part.ref_volume_m3 for part in parts)
    if abs(total - mesh_volume_m3) > 0.005 * mesh_volume_m3:
        raise _unsupported("stepped_volume_mismatch")
    return parts


def extract_slabs_from_ifc(ifc_path: Path) -> tuple[ExtractedSlabInfo, ...]:
    """Извлечь все плиты. Эталон — объём замкнутой сетки после вычитания проёмов."""
    import ifcopenshell
    from ifcopenshell import geom
    from ifcopenshell.ifcopenshell_wrapper import TriangulationElement
    from ifcopenshell.util.unit import calculate_unit_scale

    model = ifcopenshell.open(ifc_path, format=".ifc")
    mm = calculate_unit_scale(model) * 1000
    make_settings: Callable[[], geom.settings] = geom.settings
    settings = make_settings()
    settings.set("use-world-coords", True)
    settings.set("convert-back-units", False)
    settings.set("weld-vertices", True)
    result: list[ExtractedSlabInfo] = []
    for slab in model.by_type("IfcSlab"):
        items = _extrusions(slab, mm)
        base = items[0]
        same_z = _same_z([item.bottom for item in items]) and _same_z(
            [item.top for item in items]
        )
        if not same_z and slab.HasOpenings:
            raise _unsupported("stepped_slab_with_openings")
        opening_outers: list[Ring] = []
        for link in slab.HasOpenings:
            cuts = _extrusions(link.RelatedOpeningElement, mm)
            if len(cuts) != 1:
                raise _unsupported("multiple_opening_solids")
            opening = cuts[0]
            if (
                opening.holes
                or opening.bottom > base.bottom + 1e-6
                or opening.top < base.top - 1e-6
            ):
                raise _unsupported("non_through_opening")
            opening_outers.append(opening.outer)
        shape = geom.create_shape(settings, slab)
        if not isinstance(shape, TriangulationElement):
            raise _unsupported("missing_mesh")
        # Ядро суммирует знаковые объёмы тетраэдров относительно вершины сетки в м.
        mesh = _mesh_metrics(shape.geometry.verts, shape.geometry.faces)
        kind = "foundation_slab" if slab.PredefinedType == "BASESLAB" else "floor_slab"
        if not same_z:
            result.extend(_stepped_parts(slab, items, kind, mesh.volume_m3))
            continue
        spec = SlabSpec(
            element_key=f"{slab.is_a()}:{slab.GlobalId}",
            global_id=slab.GlobalId,
            mark=f"slab-{slab.id()}",
            outer_mm=base.outer,
            holes_mm=(*base.holes, *opening_outers),
            bottom_mm=base.bottom,
            top_mm=base.top,
            extra_profiles_mm=tuple((item.outer, item.holes) for item in items[1:]),
        )
        result.append(ExtractedSlabInfo(spec, mesh.volume_m3, kind))
    return tuple(result)


def _case(slabs: Sequence[ExtractedSlabInfo], digest: str, revision: str) -> PilotCase:
    # Виртуальный лист источников IFC, по строке на плиту без исходного текста.
    refs: list[EvidenceRef] = []
    candidates: list[ElementCandidate] = []
    volumes: dict[str, float] = {}
    for index, info in enumerate(slabs):
        spec = info.spec
        bottom, top = round(spec.bottom_mm), round(spec.top_mm)
        delta = _DELTA_MM if revision == "rev-2" and index == 0 else 0
        ref = EvidenceRef(
            id=f"ifc-{index}",
            document_sha256=digest,
            revision_id=revision,
            page=1,
            bbox_pt=(0, index, 1, index + 1),
            kind="ifc_slab",
        )
        refs.append(ref)
        ids = (ref.id,)
        pair = ElevationCandidate(
            id=f"level-{index}",
            mark=spec.mark,
            bottom_mm=bottom,
            top_mm=top + delta,
            thickness_mm=top + delta - bottom,
            evidence_ids=ids,
        )
        candidates.append(
            ElementCandidate(
                element_key=spec.element_key,
                kind=info.kind,
                mark=spec.mark,
                storey=spec.storey,
                plan_polygon_mm=Polygon2D(spec.outer_mm, spec.holes_mm, ids),
                extra_polygons=tuple(
                    Polygon2D(o, hs, ids) for o, hs in spec.extra_profiles_mm
                ),
                elevation_candidates=(pair,),
                evidence_ids=ids,
                resolution_source="auto_parsed",
            )
        )
        volumes[spec.element_key] = info.ref_volume_m3 * (
            1 + delta / (spec.top_mm - spec.bottom_mm)
        )
    sheet = ExtractedSheet(digest, revision, 1, 1, len(slabs), (), (), tuple(refs))
    return PilotCase((sheet,), tuple(candidates), volumes)


@dataclass(frozen=True, slots=True)
class _ModelWriter:
    directory: Path
    ctx: SectionContext
    source_ifc: Path

    def write(
        self, elements: Sequence[ResolvedElement], build_id: str
    ) -> tuple[str, str]:
        from app.services.model_ifc import model_ifc

        pending = BuildResult(build_id, None, None, tuple(elements), (), False)
        building = to_model_building(pending, ctx=self.ctx)
        self.directory.mkdir(parents=True, exist_ok=True)
        path = self.directory / f"{build_id}.ifc"
        if path.exists() and path.samefile(self.source_ifc):
            raise ValueError("output_overwrites_source")
        with path.open("wb") as stream:
            model_ifc(
                (building,),
                stream,
                project_id=uuid5(NAMESPACE_URL, self.ctx.building_key),
                project_name=self.ctx.building_label,
                moment=datetime(1970, 1, 1, tzinfo=UTC),
                view_definition="ReferenceView_V1.2",
            )
        with path.open("rb") as source:
            return str(path), file_digest(source, "sha256").hexdigest()


@dataclass(frozen=True, slots=True)
class _Body:
    global_id: str
    thickness_mm: float
    volume_m3: float


@dataclass(frozen=True, slots=True)
class _Revision:
    profile: MoscowProfileReport | None
    bodies: dict[str, _Body]
    false_bodies: int
    complete: bool


def _run_revision(
    case: PilotCase, resolver: ResolverAdapter, writer: _ModelWriter
) -> _Revision:
    """Проверить сетки и прочитать пары Tag/GlobalId именно из выгрузки."""
    import ifcopenshell

    output = CorePipeline(case, case, resolver, writer, IfcOpenShellVerifier()).run(
        case.sheets[0].revision_id
    )
    build = output.build
    if not build.ifc_path or not output.verification:
        return _Revision(None, {}, 0, False)
    path = Path(build.ifc_path)
    profile = check_moscow_ifc(path, expected_sha256=build.ifc_sha256)
    volumes = output.verification.measured_volumes_m3
    model = ifcopenshell.open(path, format=".ifc")
    bodies: dict[str, _Body] = {}
    extra = 0
    for product in model.by_type("IfcProduct"):
        if not product.Representation or product.is_a("IfcOpeningElement"):
            continue
        if not product.is_a("IfcSlab"):
            extra += 1
            continue
        key = product.Tag
        if key in bodies or key not in case.expected_volumes_m3:
            extra += 1
            continue
        # model_ifc пишет в мм. Высоту и профиль независимо сверяет верификатор.
        items = _extrusions(product, 1.0)
        thicknesses = [item.top - item.bottom for item in items]
        if not _same_z(thicknesses):
            raise _unsupported("inconsistent_slab_thickness")
        gid = product.GlobalId
        bodies[key] = _Body(gid, thicknesses[0], volumes.get(gid, 0.0))
    complete = (
        build.complete
        and profile.content_verified
        and not extra
        and bodies.keys() == case.expected_volumes_m3.keys()
    )
    return _Revision(profile, bodies, extra, complete)


def _delta_detected(r1: _Revision, r2: _Revision, keys: Sequence[str]) -> bool:
    for index, key in enumerate(keys):
        first, second = r1.bodies.get(key), r2.bodies.get(key)
        if not first or not second or min(first.volume_m3, second.volume_m3) <= 0:
            return False
        delta = second.thickness_mm - first.thickness_mm
        if not math.isclose(delta, _DELTA_MM if index == 0 else 0, abs_tol=1e-6):
            return False
        # При неизменном плане приращение сеточного объёма даёт ту же дельту.
        measured = first.thickness_mm * (second.volume_m3 / first.volume_m3 - 1)
        if not math.isclose(measured, delta, abs_tol=0.001):
            return False
    return True


def run_section_benchmark(
    source_ifc: Path,
    out_dir: Path,
    *,
    resolver_b_cmd: tuple[str, ...] | None = None,
    section_alias: str = "section-1",
    max_slabs: int | None = None,
) -> SectionBenchmarkReport:
    """Оба режима получают одни и те же две ревизии. Ошибки и стабильность
    берутся по худшему режиму, лишние тела и замечания схемы суммируются.
    Для единственной плиты неизменных пар нет, потерь идентификаторов нет.
    """
    started = perf_counter()
    if (
        not re.fullmatch(r"[\w-]+", section_alias)
        or re.fullmatch(r"[0-3][a-zA-Z0-9_$]{21}", section_alias)
        or re.fullmatch(r"[a-fA-F0-9]{32}", section_alias.replace("-", ""))
    ):
        raise ValueError("invalid_section_alias")
    if max_slabs is not None and max_slabs <= 0:
        raise ValueError("invalid_max_slabs")
    before = check_moscow_ifc(source_ifc, run_ifcopenshell_validate=False)
    slabs = sorted(extract_slabs_from_ifc(source_ifc), key=lambda s: s.spec.global_id)[
        :max_slabs
    ]
    if not slabs:
        raise ValueError("no_slabs")
    cases = tuple(_case(slabs, before.ifc_sha256, rev) for rev in ("rev-1", "rev-2"))
    ctx = SectionContext(section_alias, section_alias)
    mode_b = CliResolverAdapter(_STUB if resolver_b_cmd is None else resolver_b_cmd)
    modes: tuple[tuple[str, ResolverAdapter], ...] = (
        ("a", DeterministicResolver()),
        ("b", mode_b),
    )
    pairs: list[tuple[_Revision, _Revision]] = []
    for name, resolver in modes:
        writer = _ModelWriter(out_dir / name, ctx, source_ifc)
        r1, r2 = (_run_revision(case, resolver, writer) for case in cases)
        pairs.append((r1, r2))

    runs = [run for pair in pairs for run in pair]
    profiles = [r.profile for r in runs if r.profile]
    expected = cases[0].expected_volumes_m3
    keys = tuple(expected)
    total = math.fsum(expected.values())
    max_err = section_err = 0.0
    stability = 1.0
    for r1, r2 in pairs:
        actual = {key: body.volume_m3 for key, body in r1.bodies.items()}
        for key, ref in expected.items():
            max_err = max(max_err, abs(actual.get(key, 0.0) - ref) / ref)
        section_err = max(section_err, abs(math.fsum(actual.values()) - total) / total)
        if len(keys) > 1:
            stable = sum(
                key in r1.bodies
                and key in r2.bodies
                and r1.bodies[key].global_id == r2.bodies[key].global_id
                for key in keys[1:]
            )
            stability = min(stability, stable / (len(keys) - 1))

    return SectionBenchmarkReport(
        section_alias=section_alias,
        slab_count=len(slabs),
        # На входе схема намеренно не проверяется, content_verified всегда False.
        before_moscow_ok=(
            before.size_ok
            and before.spf_ok
            and before.ifc4_ok
            and before.reference_view_ok
            and before.entities_ok
        ),
        before_disallowed_entities=before.disallowed_entities,
        after_moscow_ok=len(profiles) == len(runs)
        and all(p.content_verified for p in profiles),
        after_disallowed_entities=tuple(
            sorted({e for p in profiles for e in p.disallowed_entities})
        ),
        after_schema_issues_count=sum(len(p.schema_issues) for p in profiles),
        volume_max_rel_err_pct=100 * max_err,
        volume_section_rel_err_pct=100 * section_err,
        false_bodies=sum(r.false_bodies for r in runs),
        global_id_stability_r1_r2=stability,
        modified_delta_detected=all(_delta_detected(r1, r2, keys) for r1, r2 in pairs),
        mode_a_complete=all(r.complete for r in pairs[0]),
        mode_b_complete=all(r.complete for r in pairs[1]),
        elapsed_s=perf_counter() - started,
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--ifc", type=Path, required=True)
    parser.add_argument("--out-dir", type=Path, required=True)
    parser.add_argument("--alias", default="section-1", help="Обезличенный код секции")
    parser.add_argument(
        "--stub-b", action="store_true", help="Локальный stub (по умолчанию)"
    )
    parser.add_argument("--max-slabs", type=int)
    args = parser.parse_args(argv)
    report = run_section_benchmark(
        args.ifc,
        args.out_dir,
        resolver_b_cmd=_STUB if args.stub_b else None,
        section_alias=args.alias,
        max_slabs=args.max_slabs,
    )
    print(report.to_json())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
