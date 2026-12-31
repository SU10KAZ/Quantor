"""Локальная нормализация эталона IFC в reference.v1.jsonl."""

from __future__ import annotations

import argparse
import json
import math
import re
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from ifcopenshell import entity_instance, geom

    from .axis_registration import AxisLine

Point = tuple[float, float, float]
MAX_BYTES = 500 * 1024 * 1024
_TOLERANCE_MM = 10.0
_KINDS = {
    "IfcSlab": "slab",
    "IfcWall": "wall",
    "IfcWallStandardCase": "wall",
    "IfcColumn": "column",
    "IfcBeam": "beam",
    "IfcDoor": "door",
    "IfcWindow": "window",
    "IfcOpeningElement": "opening",
    "IfcStair": "stair",
    "IfcStairFlight": "stair_flight",
}


@dataclass(frozen=True, slots=True)
class NormalizedReferenceElement:
    schema_version: int = field(default=1, kw_only=True)
    global_id: str
    ifc_class: str
    kind: str
    name: str
    container_storey: str | None
    actual_storey_by_z: str | None
    storey_elevation_mm: float | None
    bbox_min_mm: Point | None
    bbox_max_mm: Point | None
    centroid_mm: Point | None
    thickness_mm: float | None
    overall_width_mm: float | None
    overall_height_mm: float | None
    openings_mm: tuple[dict[str, float], ...]
    axes: tuple[str, ...] = ()
    volume_m3: float | None = None
    solid_valid: bool = True
    bim_defect_codes: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class _Geometry:
    low: Point | None = None
    high: Point | None = None
    volume: float | None = None
    defect: str | None = None
    # Размеры в осях элемента сохраняются и при повороте относительно здания.
    width: float | None = None
    depth: float | None = None

    @property
    def height(self) -> float | None:
        if self.low is None or self.high is None:
            return None
        return self.high[2] - self.low[2]


def _signed_volume(
    vertices: tuple[float, ...], faces: tuple[int, ...]
) -> tuple[float | None, str | None]:
    """Объём в м³ относительно первой вершины, с проверкой пар ориентированных рёбер."""
    if not faces or len(faces) % 3:
        return None, "open_mesh"
    x0, y0, z0 = vertices[:3]
    points = [
        (x - x0, y - y0, z - z0)
        for x, y, z in zip(vertices[::3], vertices[1::3], vertices[2::3])
    ]
    edge_counts: Counter[tuple[int, int]] = Counter()
    volumes: list[float] = []
    for i in range(0, len(faces), 3):
        a, b, c = faces[i : i + 3]
        if min(a, b, c) < 0 or max(a, b, c) >= len(points) or len({a, b, c}) < 3:
            return None, "geometry_error"
        edge_counts.update(((a, b), (b, c), (c, a)))
        ax, ay, az = points[a]
        bx, by, bz = points[b]
        cx, cy, cz = points[c]
        volumes.append(
            ax * (by * cz - bz * cy)
            + ay * (bz * cx - bx * cz)
            + az * (bx * cy - by * cx)
        )
    if any(n != 1 or edge_counts[v, u] != 1 for (u, v), n in edge_counts.items()):
        return None, "open_mesh"
    volume = math.fsum(volumes) / 6
    if not math.isfinite(volume) or volume <= 0:
        return None, "zero_volume"
    return volume, None


def _geometry(element: entity_instance, settings: geom.settings) -> _Geometry:
    import ifcopenshell
    from ifcopenshell import geom
    from ifcopenshell.util.placement import get_local_placement

    if element.Representation is None:
        return _Geometry(defect="geometry_error")
    try:
        shape = geom.create_shape(settings, element)
        mesh = getattr(shape, "geometry", None)
        if mesh is None:
            return _Geometry(defect="geometry_error")
        vertices: tuple[float, ...] = tuple(mesh.verts)
        if not vertices or len(vertices) % 3:
            return _Geometry(defect="geometry_error")
        # При convert-back-units=False геометрия всегда в метрах.
        if not all(math.isfinite(v * 1000) for v in vertices):
            return _Geometry(defect="non_finite_coords")
        xs, ys, zs = vertices[::3], vertices[1::3], vertices[2::3]
        low = (min(xs) * 1000, min(ys) * 1000, min(zs) * 1000)
        high = (max(xs) * 1000, max(ys) * 1000, max(zs) * 1000)
        volume, defect = _signed_volume(vertices, tuple(mesh.faces))
        dx, dy = high[0] - low[0], high[1] - low[1]
        if element.is_a("IfcWall") or element.is_a("IfcOpeningElement"):
            matrix = get_local_placement(element.ObjectPlacement)
            ux, uy = float(matrix[0, 0]), float(matrix[1, 0])
            along = [x * ux + y * uy for x, y in zip(xs, ys)]
            across = [y * ux - x * uy for x, y in zip(xs, ys)]
            dx = (max(along) - min(along)) * 1000
            dy = (max(across) - min(across)) * 1000
        return _Geometry(low, high, volume, defect, max(dx, dy), min(dx, dy))
    except (
        ifcopenshell.Error,
        RuntimeError,
        SystemError,
        LookupError,
        AttributeError,
        ArithmeticError,
        TypeError,
        ValueError,
    ):
        return _Geometry(defect="geometry_error")


def _classification(element: entity_instance) -> tuple[str, tuple[str, ...]]:
    from ifcopenshell.util.element import get_predefined_type, get_psets, get_type

    properties = {
        key.casefold(): value
        for pset in get_psets(element).values()
        for key, value in pset.items()
    }
    labels = properties.get("axes")
    if isinstance(labels, (tuple, list)):
        axes = tuple(sorted({str(label) for label in labels}))
    else:
        axes = tuple(sorted(set(re.findall(r"[^,;\s]+", str(labels or "")))))
    explicit = properties.get("elementkind") or properties.get("kind")
    tags = (
        explicit,
        get_predefined_type(element),
        getattr(element, "ObjectType", None),
        getattr(get_type(element), "Name", None),
        properties.get("type"),
    )
    base = _KINDS[element.is_a()]
    for tag in tags:
        if not isinstance(tag, str) or not tag.strip():
            continue
        value = re.sub(r"[\s_-]+", "", tag.casefold())
        if base == "slab":
            if value in {"baseslab", "foundation", "foundationslab"}:
                return "foundation_slab", axes
            if value in {"floor", "floorslab", "basefloor"}:
                return "floor_slab", axes
            if value in {"roof", "roofslab"}:
                return "roof_slab", axes
            if value == "landing":
                return "landing", axes
        if base == "wall":
            if value in {"shear", "shearwall"}:
                return "shear_wall", axes
            if value in {"partitioning", "partitionwall"}:
                return "partition_wall", axes
        if tag == explicit:
            return re.sub(r"[\s-]+", "_", tag.strip().casefold()), axes
    return base, axes


def _storey_name(storey: entity_instance | None) -> str | None:
    return str(storey.Name or storey.GlobalId) if storey is not None else None


def _normalize_element(
    element: entity_instance,
    geometry: _Geometry,
    levels: list[tuple[float, entity_instance]],
    openings: dict[int, _Geometry],
    mm: float,
) -> NormalizedReferenceElement:
    from ifcopenshell.util.element import get_container
    from ifcopenshell.util.placement import get_local_placement

    defects = [geometry.defect] if geometry.defect else []
    kind, axes = _classification(element)
    container = get_container(element, ifc_class="IfcBuildingStorey")
    low, high = geometry.low, geometry.high
    center: Point | None = None
    z: float | None = None
    if low is not None and high is not None:
        center = (
            (low[0] + high[0]) / 2,
            (low[1] + high[1]) / 2,
            (low[2] + high[2]) / 2,
        )
        z = low[2]
    elif element.ObjectPlacement is not None:
        try:
            z = float(get_local_placement(element.ObjectPlacement)[2, 3]) * mm
        except (RuntimeError, ArithmeticError, AttributeError, ValueError, TypeError):
            # При повреждении размещения сохраняем запись с дефектом геометрии.
            z = None
    actual: entity_instance | None = None
    elevation: float | None = None
    if z is not None:
        for level, storey in levels:
            if level > z + _TOLERANCE_MM:
                continue
            if elevation is not None and level < elevation:
                break
            # На одной отметке могут находиться этажи разных зданий.
            if actual is None or storey == container:
                actual, elevation = storey, level
    if container is not None and actual is not None and container != actual:
        defects.append("storey_z_mismatch")

    width = getattr(element, "OverallWidth", None)
    height = getattr(element, "OverallHeight", None)
    width_mm = float(width) * mm if width is not None else None
    height_mm = float(height) * mm if height is not None else None
    related = [link.RelatedOpeningElement for link in element.HasOpenings]
    if element.is_a("IfcDoor") or element.is_a("IfcWindow"):
        related.extend(link.RelatingOpeningElement for link in element.FillsVoids)
    dimensions: list[dict[str, float]] = []
    for opening in sorted(related, key=lambda item: item.GlobalId):
        cut = openings.get(opening.id())
        if cut is None or cut.width is None or cut.height is None:
            continue
        dimensions.append({"width_mm": cut.width, "height_mm": cut.height})
        differences = (
            abs(width_mm - cut.width) if width_mm is not None else 0.0,
            abs(height_mm - cut.height) if height_mm is not None else 0.0,
        )
        if (
            round(max(differences), 6) > _TOLERANCE_MM
            and "opening_dimension_mismatch" not in defects
        ):
            defects.append("opening_dimension_mismatch")

    thickness = None
    if element.is_a("IfcSlab"):
        thickness = geometry.height
    elif element.is_a("IfcWall"):
        thickness = geometry.depth
    return NormalizedReferenceElement(
        global_id=str(element.GlobalId),
        ifc_class=element.is_a(),
        kind=kind,
        name=str(element.Name or ""),
        container_storey=_storey_name(container),
        actual_storey_by_z=_storey_name(actual),
        storey_elevation_mm=elevation,
        bbox_min_mm=low,
        bbox_max_mm=high,
        centroid_mm=center,
        thickness_mm=thickness,
        overall_width_mm=width_mm,
        overall_height_mm=height_mm,
        openings_mm=tuple(dimensions),
        axes=axes,
        volume_m3=geometry.volume,
        solid_valid=geometry.defect is None,
        bim_defect_codes=tuple(defects),
    )


def normalize_reference(
    ifc_path: Path, *, max_bytes: int = MAX_BYTES
) -> tuple[NormalizedReferenceElement, ...]:
    if ifc_path.stat().st_size > max_bytes:
        raise ValueError("файл превышает лимит max_bytes")

    import ifcopenshell
    from ifcopenshell import geom
    from ifcopenshell.util.placement import get_storey_elevation
    from ifcopenshell.util.unit import calculate_unit_scale

    model = ifcopenshell.open(ifc_path, format=".ifc")
    mm = calculate_unit_scale(model) * 1000.0
    make_settings: Callable[[], geom.settings] = geom.settings
    settings = make_settings()
    settings.set("use-world-coords", True)
    settings.set("weld-vertices", True)
    settings.set("convert-back-units", False)
    levels = [
        (float(get_storey_elevation(s)) * mm, s)
        for s in model.by_type("IfcBuildingStorey")
        if s.ObjectPlacement is not None or s.Elevation is not None
    ]
    levels.sort(key=lambda pair: (-pair[0], pair[1].GlobalId))
    openings = {
        opening.id(): _geometry(opening, settings)
        for opening in model.by_type("IfcOpeningElement")
    }
    rows = [
        _normalize_element(
            element,
            openings.get(element.id()) or _geometry(element, settings),
            levels,
            openings,
            mm,
        )
        for element in model.by_type("IfcElement")
        if element.is_a() in _KINDS
    ]
    return tuple(sorted(rows, key=lambda row: row.global_id))


_Matrix = tuple[tuple[float, ...], ...]


def _xyz(coords: tuple[float, ...]) -> Point:
    return (
        float(coords[0]),
        float(coords[1]),
        float(coords[2]) if len(coords) > 2 else 0.0,
    )


def _unit_vector(vector: Point) -> Point:
    length = math.hypot(*vector)
    if not math.isfinite(length) or length == 0:
        raise ValueError("Некорректное направление размещения сетки")
    return vector[0] / length, vector[1] / length, vector[2] / length


def _cross(u: Point, v: Point) -> Point:
    return (
        u[1] * v[2] - u[2] * v[1],
        u[2] * v[0] - u[0] * v[2],
        u[0] * v[1] - u[1] * v[0],
    )


def _grid_matrix(placement: entity_instance | None) -> _Matrix:
    """Резервный расчёт цепочки IfcLocalPlacement без IfcOpenShell."""
    matrix: _Matrix = (
        (1, 0, 0, 0),
        (0, 1, 0, 0),
        (0, 0, 1, 0),
        (0, 0, 0, 1),
    )
    seen: set[int] = set()
    while placement is not None:
        key = placement.id() if hasattr(placement, "id") else id(placement)
        if key in seen:
            raise ValueError("Цикл в размещении сетки")
        seen.add(key)
        local = placement.RelativePlacement
        origin = _xyz(local.Location.Coordinates)
        axis = getattr(local, "Axis", None)
        ref = getattr(local, "RefDirection", None)
        z = _unit_vector(_xyz(axis.DirectionRatios)) if axis else (0.0, 0.0, 1.0)
        x = _xyz(ref.DirectionRatios) if ref else (1.0, 0.0, 0.0)
        y = _unit_vector(_cross(z, x))
        x = _cross(y, z)
        rows = (*zip(x, y, z, origin), (0.0, 0.0, 0.0, 1.0))
        matrix = tuple(
            tuple(math.sumprod(row, col) for col in zip(*matrix)) for row in rows
        )
        placement = getattr(placement, "PlacementRelTo", None)
    return matrix


def _grid_unit_mm(projects: Iterable[entity_instance]) -> float:
    """Для простых моделей без util используем единицы СИ, по умолчанию метры."""
    project = next(iter(projects), None)
    assignment = getattr(project, "UnitsInContext", None)
    for unit in getattr(assignment, "Units", ()):
        if unit.UnitType == "LENGTHUNIT":
            factors = {None: 1000.0, "MILLI": 1.0, "CENTI": 10.0, "DECI": 100.0}
            prefix = getattr(unit, "Prefix", None)
            if unit.Name != "METRE" or prefix not in factors:
                raise ValueError("Неизвестная единица длины сетки")
            return factors[prefix]
    return 1000.0


def _grid_points(curve: entity_instance) -> list[Point]:
    points = getattr(curve, "Points", None)
    if points is None:
        return []
    if not hasattr(points, "CoordList"):
        return [_xyz(p.Coordinates) for p in points]
    coords = points.CoordList
    segments = getattr(curve, "Segments", None)
    if not segments:
        return [_xyz(p) for p in coords]
    # Индексы IFC начинаются с единицы. Дуги нельзя заменять хордами.
    result: list[Point] = []
    for segment in segments:
        if not segment.is_a("IfcLineIndex"):
            return []
        for index in segment.wrappedValue:
            if not 1 <= index <= len(coords):
                raise ValueError("Ошибочный индекс точки оси")
            result.append(_xyz(coords[index - 1]))
    return result


def _grid_line(axis: entity_instance, matrix: _Matrix, mm: float) -> AxisLine | None:
    from .axis_registration import AxisLine

    label = getattr(axis, "AxisTag", None)
    if not label:
        return None
    points = _grid_points(axis.AxisCurve)
    if len(points) < 2:
        return None
    xy = [
        (
            float(math.sumprod(matrix[0], (*p, 1.0))) * mm,
            float(math.sumprod(matrix[1], (*p, 1.0))) * mm,
        )
        for p in points
    ]
    if not getattr(axis, "SameSense", True):
        xy.reverse()
    start, end = xy[0], xy[-1]
    dx, dy = end[0] - start[0], end[1] - start[1]
    # Ломаная с изломом не задаёт единственную прямую ось.
    tolerance = 1e-6 * math.hypot(dx, dy)
    if any(
        abs(dx * (y - start[1]) - dy * (x - start[0])) > tolerance for x, y in xy[1:-1]
    ):
        return None
    return AxisLine(label, start, end)


def extract_ifc_grid_axes(ifc_model: Any) -> list[AxisLine]:
    """Прямые оси сеток в той же мировой системе мм, что и normalize_reference."""
    from .axis_registration import RegistrationError

    grids = ifc_model.by_type("IfcGrid")
    if not grids:
        return []

    placement: Callable[[Any], Any] = _grid_matrix
    mm: float | None = None
    try:
        import ifcopenshell
        from ifcopenshell.util.placement import get_local_placement
        from ifcopenshell.util.unit import calculate_unit_scale
    except ImportError:
        pass
    else:
        if isinstance(ifc_model, ifcopenshell.file):
            mm = calculate_unit_scale(ifc_model) * 1000.0
            placement = get_local_placement
    axes: list[AxisLine] = []
    try:
        if mm is None:
            mm = _grid_unit_mm(ifc_model.by_type("IfcProject"))
        if not math.isfinite(mm) or mm <= 0:
            raise RegistrationError("Некорректная единица длины сетки")
        for grid in grids:
            matrix = placement(getattr(grid, "ObjectPlacement", None))
            for group in ("UAxes", "VAxes", "WAxes"):
                for axis in getattr(grid, group, None) or ():
                    line = _grid_line(axis, matrix, mm)
                    if line is not None:
                        axes.append(line)
    except RegistrationError:
        raise
    except (AttributeError, LookupError, ArithmeticError, TypeError, ValueError) as exc:
        raise RegistrationError("Некорректная сетка IFC") from exc
    return axes


def write_reference_jsonl(
    path: Path, elements: Iterable[NormalizedReferenceElement]
) -> None:
    with path.open("w", encoding="utf-8", newline="\n") as stream:
        for row in sorted(elements, key=lambda item: item.global_id):
            json.dump(
                asdict(row), stream, ensure_ascii=False, sort_keys=True, allow_nan=False
            )
            stream.write("\n")


def read_reference_jsonl(path: Path) -> tuple[NormalizedReferenceElement, ...]:
    rows: list[NormalizedReferenceElement] = []
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            raw = json.loads(line)
            if raw["schema_version"] != 1:
                raise ValueError("Неизвестная версия reference")
            for key in ("bbox_min_mm", "bbox_max_mm", "centroid_mm"):
                if raw[key] is not None:
                    raw[key] = tuple(raw[key])
            for key in ("openings_mm", "axes", "bim_defect_codes"):
                raw[key] = tuple(raw.get(key, ()))
            rows.append(NormalizedReferenceElement(**raw))
    return tuple(sorted(rows, key=lambda row: row.global_id))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ifc", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--max-bytes", type=int, default=MAX_BYTES)
    args = parser.parse_args()
    rows = normalize_reference(args.ifc, max_bytes=args.max_bytes)
    write_reference_jsonl(args.out, rows)


if __name__ == "__main__":
    main()
