"""Запись плит в IFC4 STEP и независимая проверка геометрии в метрах."""

from __future__ import annotations

import json
import re
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import KW_ONLY, dataclass, replace
from hashlib import file_digest
from itertools import pairwise
from math import dist, fsum, isfinite
from pathlib import Path
from typing import TYPE_CHECKING, Literal, TextIO
from uuid import NAMESPACE_URL, UUID, uuid5

from ._rv12_entities import RV12_ENTITIES
from .contracts import AssumptionRef, ResolvedElement, VerificationReport

ViewDefinition = Literal["ReferenceView_V1.2", "CoordinationView"]
Point = tuple[float, float]
Ring = tuple[Point, ...]
Edge = tuple[Point, Point]
_ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz_$"
ASSUMPTION_SET = "Quantor_Assumption"


@dataclass(frozen=True, slots=True)
class SlabSpec:
    element_key: str
    global_id: str
    mark: str
    outer_mm: Ring
    holes_mm: tuple[Ring, ...]
    bottom_mm: float
    top_mm: float
    storey: str | None = None
    extra_profiles_mm: tuple[tuple[Ring, tuple[Ring, ...]], ...] = ()

    @property
    def profiles_mm(self) -> tuple[tuple[Ring, tuple[Ring, ...]], ...]:
        return ((self.outer_mm, self.holes_mm), *self.extra_profiles_mm)

    @property
    def openings_mm(self) -> tuple[Ring, ...]:
        return tuple(hole for _, holes in self.profiles_mm for hole in holes)

    @property
    def volume_m3(self) -> float:
        area = fsum(
            _area(outer) - fsum(map(_area, holes)) for outer, holes in self.profiles_mm
        )
        return area * (self.top_mm - self.bottom_mm) / 1e9


def _slabs(elements: Sequence[ResolvedElement]) -> tuple[SlabSpec, ...]:
    return tuple(
        SlabSpec(
            element_key=el.element_key,
            global_id=el.global_id,
            mark=el.mark,
            outer_mm=el.plan_polygon_mm.outer,
            holes_mm=el.plan_polygon_mm.holes,
            bottom_mm=el.bottom_mm,
            top_mm=el.top_mm,
            storey=el.storey,
            extra_profiles_mm=tuple((p.outer, p.holes) for p in el.extra_polygons),
        )
        for el in elements
    )


def _area(ring: Ring) -> float:
    x, y = ring[0]
    return (
        abs(
            fsum(
                (ax - x) * (by - y) - (ay - y) * (bx - x)
                for (ax, ay), (bx, by) in pairwise(ring)
            )
        )
        / 2
    )


def _text(value: str) -> str:
    if value.isascii() and value.isprintable() and "\\" not in value:
        return "'" + value.replace("'", "''") + "'"
    return "'\\X2\\" + value.encode("utf-16-be").hex().upper() + "\\X0\\'"


def _number(value: float) -> str:
    mantissa, separator, exponent = str(float(value)).upper().partition("E")
    if "." not in mantissa:
        mantissa += "."
    return mantissa + separator + exponent


class _Step:
    def __init__(
        self, stream: TextIO, namespace: UUID, view_definition: ViewDefinition
    ) -> None:
        self.stream = stream
        self.namespace = namespace
        self.view_definition = view_definition
        self.count = 0

    def guid(self, key: str) -> str:
        number = uuid5(self.namespace, key).int
        return _text("".join(_ALPHABET[(number >> i) & 63] for i in range(126, -1, -6)))

    def add(self, entity: str) -> str:
        if self.view_definition == "ReferenceView_V1.2":
            name = entity.partition("(")[0]
            if name not in RV12_ENTITIES:
                raise ValueError(f"{name} не входит в ReferenceView_V1.2")
        self.count += 1
        ref = f"#{self.count}"
        self.stream.write(f"{ref}={entity};\n")
        return ref

    def axis(self, z: float) -> str:
        point = self.add(f"IFCCARTESIANPOINT((0.,0.,{_number(z)}))")
        return self.add(f"IFCAXIS2PLACEMENT3D({point},$,$)")

    def curve(self, ring: Ring) -> str:
        if ring[-1] == ring[0]:
            ring = ring[:-1]
        if self.view_definition == "ReferenceView_V1.2":
            coords = ",".join(f"({_number(x)},{_number(y)})" for x, y in ring)
            point_list = self.add(f"IFCCARTESIANPOINTLIST2D(({coords}))")
            indices = ",".join(str(i) for i in range(1, len(ring) + 1))
            return self.add(
                f"IFCINDEXEDPOLYCURVE({point_list},(IFCLINEINDEX(({indices},1))),.F.)"
            )
        points = [
            self.add(f"IFCCARTESIANPOINT(({_number(x)},{_number(y)}))") for x, y in ring
        ]
        points.append(points[0])
        return self.add(f"IFCPOLYLINE(({','.join(points)}))")

    def body(
        self, rings: Iterable[Ring], depth: float, context: str, origin: str, up: str
    ) -> str:
        solids: list[str] = []
        for ring in rings:
            curve = self.curve(ring)
            profile = self.add(f"IFCARBITRARYCLOSEDPROFILEDEF(.AREA.,$,{curve})")
            solid = self.add(
                f"IFCEXTRUDEDAREASOLID({profile},{origin},{up},{_number(depth)})"
            )
            solids.append(solid)
        rep = self.add(
            f"IFCSHAPEREPRESENTATION({context},'Body','SweptSolid',({','.join(solids)}))"
        )
        return self.add(f"IFCPRODUCTDEFINITIONSHAPE($,$,({rep}))")


def _write_assumptions(
    step: _Step, element: str, global_id: str, refs: tuple[AssumptionRef, ...]
) -> None:
    # Один набор на тело. При нескольких допущениях порядок значений одинаков
    # во всех полях, чтобы вопрос можно было связать с правилом и пакетом.
    fields: dict[str, Sequence[object]] = {
        "SkillId": [r.skill_id for r in refs],
        "SkillVersion": [r.skill_version for r in refs],
        "PackageSha256": [r.package_sha256 for r in refs],
        "RuleId": [r.rule_id for r in refs],
        "Rationale": [r.rationale for r in refs],
        "Alternatives": [r.alternatives for r in refs],
        "QuestionForEngineer": [r.question_for_engineer for r in refs],
        "VolumeImpactNote": [r.volume_impact_note or "" for r in refs],
    }
    properties: list[str] = []
    for name, values in fields.items():
        value = values[0] if len(refs) == 1 else values
        text = (
            value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
        )
        properties.append(
            step.add(f"IFCPROPERTYSINGLEVALUE('{name}',$,IFCTEXT({_text(text)}),$)")
        )
    pset_id = step.guid("assumption:" + global_id)
    pset = step.add(
        f"IFCPROPERTYSET({pset_id},$,'{ASSUMPTION_SET}',$,({','.join(properties)}))"
    )
    rel_id = step.guid("assumption-link:" + global_id)
    step.add(f"IFCRELDEFINESBYPROPERTIES({rel_id},$,$,$,({element}),{pset})")


def _write_model(
    step: _Step,
    slabs: Sequence[SlabSpec],
    assumptions: Mapping[str, tuple[AssumptionRef, ...]],
) -> None:
    add, guid = step.add, step.guid
    origin = step.axis(0)
    up = add("IFCDIRECTION((0.,0.,1.))")
    context = add(f"IFCGEOMETRICREPRESENTATIONCONTEXT($,'Model',3,1.E-05,{origin},$)")
    body = add(
        f"IFCGEOMETRICREPRESENTATIONSUBCONTEXT('Body','Model',*,*,*,*,{context},$,.MODEL_VIEW.,$)"
    )
    length = add("IFCSIUNIT(*,.LENGTHUNIT.,.MILLI.,.METRE.)")
    area = add("IFCSIUNIT(*,.AREAUNIT.,$,.SQUARE_METRE.)")
    volume = add("IFCSIUNIT(*,.VOLUMEUNIT.,$,.CUBIC_METRE.)")
    units = add(f"IFCUNITASSIGNMENT(({length},{area},{volume}))")
    project = add(
        f"IFCPROJECT({guid('project')},$,'Quantor',$,$,$,$,({context}),{units})"
    )
    site_pos = add(f"IFCLOCALPLACEMENT($,{origin})")
    site = add(
        f"IFCSITE({guid('site')},$,'Site',$,$,{site_pos},$,$,.ELEMENT.,$,$,$,$,$)"
    )
    building_pos = add(f"IFCLOCALPLACEMENT({site_pos},{origin})")
    building = add(
        f"IFCBUILDING({guid('building')},$,'Building',$,$,{building_pos},$,$,.ELEMENT.,$,$,$)"
    )
    add(f"IFCRELAGGREGATES({guid('sites')},$,$,$,{project},({site}))")
    add(f"IFCRELAGGREGATES({guid('buildings')},$,$,$,{site},({building}))")

    grouped: dict[str, list[SlabSpec]] = defaultdict(list)
    for slab in slabs:
        grouped[slab.storey or "Storey"].append(slab)
    storeys: list[str] = []
    for name, group in grouped.items():
        pos = add(f"IFCLOCALPLACEMENT({building_pos},{origin})")
        storey = add(
            f"IFCBUILDINGSTOREY({guid('storey:' + name)},$,{_text(name)},$,$,{pos},$,$,.ELEMENT.,$)"
        )
        storeys.append(storey)
        elements: list[str] = []
        for slab in group:
            depth = slab.top_mm - slab.bottom_mm
            placement = add(f"IFCLOCALPLACEMENT({pos},{step.axis(slab.bottom_mm)})")
            outers = (outer for outer, _ in slab.profiles_mm)
            shape = step.body(outers, depth, body, origin, up)
            element = add(
                f"IFCSLAB({_text(slab.global_id)},$,{_text(slab.mark)},$,$,"
                f"{placement},{shape},{_text(slab.element_key)},.FLOOR.)"
            )
            elements.append(element)
            if slab.global_id in assumptions:
                _write_assumptions(
                    step, element, slab.global_id, assumptions[slab.global_id]
                )
            for i, hole in enumerate(slab.openings_mm):
                key = f"{slab.global_id}:{i}"
                local = add(f"IFCLOCALPLACEMENT({placement},{origin})")
                cut = step.body((hole,), depth, body, origin, up)
                opening = add(
                    f"IFCOPENINGELEMENT({guid('opening:' + key)},$,'Opening',$,$,"
                    f"{local},{cut},$,.OPENING.)"
                )
                add(
                    f"IFCRELVOIDSELEMENT({guid('void:' + key)},$,$,$,{element},{opening})"
                )
        add(
            f"IFCRELCONTAINEDINSPATIALSTRUCTURE({guid('contains:' + name)},$,$,$,({','.join(elements)}),{storey})"
        )
    if storeys:
        add(
            f"IFCRELAGGREGATES({guid('storeys')},$,$,$,{building},({','.join(storeys)}))"
        )


def write_slabs_ifc(
    slabs: Sequence[SlabSpec],
    out_path: Path,
    *,
    view_definition: ViewDefinition = "ReferenceView_V1.2",
) -> str:
    """Записать IFC4 без загрузки IfcOpenShell. Координаты и высоты заданы в мм."""
    return _write_slabs(slabs, out_path, view_definition, {})


def _write_slabs(
    slabs: Sequence[SlabSpec],
    out_path: Path,
    view_definition: ViewDefinition,
    assumptions: Mapping[str, tuple[AssumptionRef, ...]],
) -> str:
    if view_definition not in ("ReferenceView_V1.2", "CoordinationView"):
        raise ValueError(f"Неизвестный профиль IFC {view_definition}")
    ids: set[str] = set()
    for slab in slabs:
        if (
            not re.fullmatch(r"[0-3][a-zA-Z0-9_$]{21}", slab.global_id)
            or slab.global_id in ids
        ):
            raise ValueError(f"{slab.element_key} — неверный или повторный GlobalId")
        ids.add(slab.global_id)
        depth = slab.top_mm - slab.bottom_mm
        if not isfinite(depth) or depth <= 0:
            raise ValueError(f"{slab.element_key} — неверная толщина")
        for outer, holes in slab.profiles_mm:
            for ring in (outer, *holes):
                if (
                    len(ring) < 3
                    or not all(isfinite(c) for p in ring for c in p)
                    or _area(ring) <= 0
                ):
                    raise ValueError(f"{slab.element_key} — вырожденный контур")
    namespace = uuid5(NAMESPACE_URL, "quantor:slabs:" + ",".join(sorted(ids)))
    with out_path.open("w", encoding="ascii", newline="\n") as stream:
        stream.write(
            "ISO-10303-21;\nHEADER;\n"
            f"FILE_DESCRIPTION(('ViewDefinition [{view_definition}]'),'2;1');\n"
            "FILE_NAME('slabs.ifc','1970-01-01T00:00:00',('Quantor'),('Quantor'),'Quantor','Quantor','');\n"
            "FILE_SCHEMA(('IFC4'));\nENDSEC;\nDATA;\n"
        )
        _write_model(_Step(stream, namespace, view_definition), slabs, assumptions)
        stream.write("ENDSEC;\nEND-ISO-10303-21;\n")
    with out_path.open("rb") as source:
        return file_digest(source, "sha256").hexdigest()


def _translated(slab: SlabSpec, offset_mm: tuple[float, float, float]) -> SlabSpec:
    x, y, z = offset_mm

    def shift(ring: Ring) -> Ring:
        return tuple((px + x, py + y) for px, py in ring)

    profiles = tuple(
        (shift(outer), tuple(map(shift, holes))) for outer, holes in slab.profiles_mm
    )
    return replace(
        slab,
        outer_mm=profiles[0][0],
        holes_mm=profiles[0][1],
        extra_profiles_mm=profiles[1:],
        bottom_mm=slab.bottom_mm + z,
        top_mm=slab.top_mm + z,
    )


def write_assumptions_draft_ifc(
    elements: Sequence[ResolvedElement],
    out_path: Path,
    *,
    accepted_path: Path | None = None,
    offset_mm: tuple[float, float, float] = (0.0, 0.0, 0.0),
) -> tuple[Path, str]:
    """Записать только допущения в отдельный IFC для проверки инженером."""
    suffix = "-assumptions-draft.ifc"
    if not out_path.name.endswith(suffix):
        out_path = out_path.with_name(out_path.stem + suffix)
    if accepted_path is not None and (
        out_path.resolve() == accepted_path.resolve()
        or (
            out_path.exists()
            and accepted_path.exists()
            and out_path.samefile(accepted_path)
        )
    ):
        raise ValueError("Черновик допущений затёр бы принятый IFC")
    draft = tuple(e for e in elements if e.has_skill_assumption)
    refs = {
        e.global_id: tuple(dict.fromkeys((*e.assumptions, *e.decision.assumptions)))
        for e in draft
    }
    if not draft or not all(refs.values()):
        raise ValueError("Для черновика нужны описания допущений")
    slabs = _slabs(draft)
    if any(offset_mm):
        slabs = tuple(_translated(slab, offset_mm) for slab in slabs)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    digest = _write_slabs(slabs, out_path, "ReferenceView_V1.2", refs)
    return out_path, digest


@dataclass(frozen=True, slots=True)
class StepIfcWriter:
    """Адаптер записи построенных плит с идентификаторами конвейера."""

    output_dir: Path
    _: KW_ONLY
    view_definition: ViewDefinition = "ReferenceView_V1.2"

    def write(
        self, elements: Sequence[ResolvedElement], build_id: str
    ) -> tuple[str, str]:
        if any(e.has_skill_assumption for e in elements):
            raise ValueError("Допущения запрещены в принятом IFC")
        if (
            not build_id
            or build_id in (".", "..")
            or "/" in build_id
            or "\\" in build_id
        ):
            raise ValueError("build_id должен быть именем файла без пути")
        self.output_dir.mkdir(parents=True, exist_ok=True)
        path = self.output_dir / f"{build_id}.ifc"
        digest = write_slabs_ifc(
            _slabs(elements), path, view_definition=self.view_definition
        )
        return str(path), digest


@dataclass(frozen=True, slots=True)
class _Mesh:
    bbox_mm: tuple[float, ...]
    volume_m3: float
    holes: int | None
    components: int
    has_pinched_edges: bool
    boundary_mm: tuple[Edge, ...]


def _mesh_metrics(vertices: tuple[float, ...], faces: tuple[int, ...]) -> _Mesh:
    """Габариты в мм, объём в м³ и топология замкнутой сетки."""
    if not vertices or not faces or len(vertices) % 3 or len(faces) % 3:
        raise ValueError("Пустая или неполная треугольная сетка")
    if not all(map(isfinite, vertices)):
        raise ValueError("Неконечные координаты сетки")
    axes = (vertices[::3], vertices[1::3], vertices[2::3])
    bbox = tuple(fn(axis) * 1000 for fn in (min, max) for axis in axes)
    if not all(map(isfinite, bbox)):
        raise ValueError("Неконечные габариты сетки")
    # Перенос начала отсчёта уменьшает потерю точности вдали от начала проекта.
    x0, y0, z0 = vertices[:3]
    points = [(x - x0, y - y0, z - z0) for x, y, z in zip(*axes)]
    edge_counts: Counter[tuple[int, int]] = Counter()
    adjacent: list[set[int]] = [set() for _ in points]
    volumes: list[float] = []
    xy = [(x * 1000, y * 1000) for x, y in zip(axes[0], axes[1])]
    z = axes[2]
    boundary: set[Edge] = set()
    for i in range(0, len(faces), 3):
        a, b, c = faces[i : i + 3]
        if min(a, b, c) < 0 or max(a, b, c) >= len(points) or len({a, b, c}) != 3:
            raise ValueError("Неверные индексы треугольника")
        for u, v in ((a, b), (b, c), (c, a)):
            edge_counts[u, v] += 1
            adjacent[u].add(v)
            adjacent[v].add(u)
            # Горизонтальные рёбра боковых граней дают фактический профиль
            # плиты и вырезов без диагоналей триангуляции крышек.
            if z[u] == z[v] and not z[a] == z[b] == z[c]:
                boundary.add((min(xy[u], xy[v]), max(xy[u], xy[v])))
        ax, ay, az = points[a]
        bx, by, bz = points[b]
        cx, cy, cz = points[c]
        volumes.append(
            ax * (by * cz - bz * cy)
            + ay * (bz * cx - bx * cz)
            + az * (bx * cy - by * cx)
        )
    if any(edge_counts[v, u] != count for (u, v), count in edge_counts.items()):
        raise ValueError("Незамкнутая сетка")
    if not all(adjacent):
        raise ValueError("Неиспользуемые вершины сетки")
    components = 0
    visited: set[int] = set()
    for start in range(len(points)):
        if start in visited:
            continue
        components += 1
        pending = [start]
        visited.add(start)
        while pending:
            u = pending.pop()
            for v in adjacent[u]:
                if v not in visited:
                    visited.add(v)
                    pending.append(v)

    # При касании тел по ребру формула Эйлера для замкнутых поверхностей неприменима.
    has_pinched_edges = any(count > 1 for count in edge_counts.values())
    holes: int | None = None
    if not has_pinched_edges:
        euler = len(points) - len(faces) // 2 + len(faces) // 3
        if euler > 2 * components or euler % 2:
            raise ValueError("Некорректная топология сетки")
        holes = components - euler // 2
    volume = abs(fsum(volumes)) / 6
    if not isfinite(volume) or volume <= 0:
        raise ValueError("Некорректный объём сетки")
    return _Mesh(bbox, volume, holes, components, has_pinched_edges, tuple(boundary))


def _on_boundary(p: Point, edges: tuple[Edge, ...], tol: float) -> bool:
    x, y = p
    for a, b in edges:
        if (
            min(a[0], b[0]) - tol <= x <= max(a[0], b[0]) + tol
            and min(a[1], b[1]) - tol <= y <= max(a[1], b[1]) + tol
            and abs((x - a[0]) * (b[1] - a[1]) - (y - a[1]) * (b[0] - a[0]))
            <= tol * dist(a, b)
        ):
            return True
    return False


def _same_profile(slab: SlabSpec, actual: tuple[Edge, ...], tol: float) -> bool:
    expected = tuple(
        (a, b)
        for outer, holes in slab.profiles_mm
        for ring in (outer, *holes)
        for a, b in pairwise((*ring, ring[0]))
        if a != b
    )
    # Дробление прямых в IFC может отличаться от исходного контура.
    for source, target in ((actual, expected), (expected, actual)):
        for a, b in source:
            middle = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)
            if not all(_on_boundary(p, target, tol) for p in (a, middle, b)):
                return False
    return True


def _compare(
    slab: SlabSpec,
    mesh: _Mesh,
    tol_mm: float,
    vol_rel_tol: float,
) -> list[str]:
    errors: list[str] = []
    bbox, volume = mesh.bbox_mm, mesh.volume_m3
    profiles = slab.profiles_mm
    xs, ys = zip(*(point for outer, _ in profiles for point in outer))
    expected = (min(xs), min(ys), slab.bottom_mm, max(xs), max(ys), slab.top_mm)
    if any(abs(a - b) > tol_mm for a, b in zip(bbox, expected, strict=True)):
        errors.append(f"{slab.global_id} — bbox {bbox} мм, ожидалось {expected} мм")
    expected_components = len(profiles)
    expected_openings = len(slab.openings_mm)
    min_components = 1 if mesh.has_pinched_edges else expected_components
    if not min_components <= mesh.components <= expected_components:
        errors.append(
            f"{slab.global_id} — компонент связности {mesh.components}, "
            f"профилей {expected_components}"
        )
    if not mesh.has_pinched_edges and mesh.holes != expected_openings:
        errors.append(
            f"{slab.global_id} — сквозных отверстий {mesh.holes}, ожидалось {expected_openings}"
        )
    if not _same_profile(slab, mesh.boundary_mm, tol_mm):
        errors.append(f"{slab.global_id} — смещён или изменён профиль плиты или выреза")
    target = slab.volume_m3
    if (
        not isfinite(target)
        or target <= 0
        or abs(volume - target) > vol_rel_tol * target
    ):
        errors.append(
            f"{slab.global_id} — объём {volume:.9g} м³, ожидалось {target:.9g} м³"
        )
    return errors


def verify_ifc(
    ifc_path: Path,
    expected_slabs: Sequence[SlabSpec],
    tol_mm: float = 0.5,
    vol_rel_tol: float = 0.005,
    *,
    expected_sha256: str | None = None,
    allowed_non_slab_classes: Sequence[str] = (),
) -> VerificationReport:
    """Сверить отверстия и сетки плит. Разрешённые сопутствующие классы не измеряются."""
    digest = ""
    issues: list[str] = []
    volumes: dict[str, float] = {}
    expected = {s.global_id: s for s in expected_slabs}
    if len(expected) != len(expected_slabs):
        issues.append("Повтор GlobalId в ожидаемых плитах")
    try:
        if not all(isfinite(t) and t >= 0 for t in (tol_mm, vol_rel_tol)):
            raise ValueError("Недопустимый допуск проверки")
        with ifc_path.open("rb") as source:
            digest = file_digest(source, "sha256").hexdigest()
            if expected_sha256 is not None and digest != expected_sha256:
                return VerificationReport(
                    digest, False, 0, ("Не совпадает SHA-256 файла IFC",), {}
                )
            # Читатель STEP может восстановить часть сущностей из оборванного файла.
            size = source.seek(0, 2)
            source.seek(max(0, size - 4096))
            if not re.search(rb"ENDSEC;\s*END-ISO-10303-21;\s*$", source.read()):
                raise ValueError("Повреждён или обрезан конец файла STEP")

        import ifcopenshell
        from ifcopenshell import geom, ifcopenshell_wrapper

        # В IfcOpenShell 0.9 изменилось имя класса триангуляции.
        if TYPE_CHECKING or hasattr(ifcopenshell_wrapper, "TriangulationElement"):
            from ifcopenshell.ifcopenshell_wrapper import TriangulationElement
        else:
            TriangulationElement = ifcopenshell_wrapper.triangulation_element
    except (OSError, ImportError, ValueError) as exc:
        return VerificationReport(digest, False, 0, (f"Ошибка чтения IFC ({exc})",), {})

    # Ошибки синтаксиса STEP, нативного построителя и неполных связей IFC.
    read_errors = (
        ifcopenshell.Error,
        OSError,
        RuntimeError,
        SystemError,
        LookupError,
        AttributeError,
        ArithmeticError,
        TypeError,
        ValueError,
    )
    try:
        model = ifcopenshell.open(ifc_path, format=".ifc")
        if model.schema != "IFC4":
            issues.append(f"Ожидалась схема IFC4, получена {model.schema}")
        make_settings: Callable[[], geom.settings] = geom.settings
        settings = make_settings()
        settings.set("use-world-coords", True)
        settings.set("weld-vertices", True)
        settings.set("convert-back-units", False)
        seen: set[str] = set()
        for element in model.by_type("IfcProduct"):
            if element.is_a("IfcGrid"):
                continue
            gid = str(element.GlobalId)
            if element.is_a("IfcOpeningElement"):
                links = element.VoidsElements
                if len(links) != 1 or not links[0].RelatingBuildingElement.is_a(
                    "IfcSlab"
                ):
                    issues.append(f"{gid} — проём без связи с плитой")
                continue
            if not element.is_a("IfcSlab"):
                if (
                    element.Representation is not None
                    and element.is_a() not in allowed_non_slab_classes
                ):
                    issues.append(f"{gid} — лишнее тело {element.is_a()}")
                continue
            if gid in seen:
                issues.append(f"{gid} — повтор GlobalId плиты")
                continue
            seen.add(gid)
            slab = expected.get(gid)
            if slab is None:
                issues.append(f"{gid} — лишняя плита")
            try:
                inner_curve_count = sum(
                    len(getattr(item.SweptArea, "InnerCurves", ()) or ())
                    for rep in element.Representation.Representations
                    if rep.RepresentationIdentifier == "Body"
                    for item in rep.Items
                    if item.is_a("IfcExtrudedAreaSolid")
                )
                declared = len(element.HasOpenings) + inner_curve_count
                if slab is not None and declared != len(slab.openings_mm):
                    issues.append(
                        f"{gid} — объявлено отверстий {declared}, "
                        f"ожидалось {len(slab.openings_mm)}"
                    )
                shape = geom.create_shape(settings, element)
                if not isinstance(shape, TriangulationElement):
                    raise TypeError("IfcOpenShell не вернул триангуляцию")
                mesh = _mesh_metrics(shape.geometry.verts, shape.geometry.faces)
                volumes[gid] = mesh.volume_m3
                if slab is not None:
                    issues.extend(_compare(slab, mesh, tol_mm, vol_rel_tol))
            except read_errors as exc:
                issues.append(f"{gid} — ошибка проверки геометрии IFC ({exc})")
        for missing in sorted(expected.keys() - seen):
            issues.append(f"{missing} — отсутствует плита")
    except read_errors as exc:
        issues.append(f"Ошибка чтения IFC ({exc})")
    return VerificationReport(digest, not issues, len(volumes), tuple(issues), volumes)


@dataclass(frozen=True, slots=True, kw_only=True)
class IfcOpenShellVerifier:
    """Перед разбором STEP сверить хеш с результатом записи конвейера."""

    tol_mm: float = 0.5
    vol_rel_tol: float = 0.005

    def verify(
        self, ifc_path: str, ifc_sha256: str, elements: Sequence[ResolvedElement]
    ) -> VerificationReport:
        return verify_ifc(
            Path(ifc_path),
            _slabs(elements),
            tol_mm=self.tol_mm,
            vol_rel_tol=self.vol_rel_tol,
            expected_sha256=ifc_sha256,
        )
