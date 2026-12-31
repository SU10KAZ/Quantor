"""Марши и площадки лестниц для выгрузки IFC (PR-C5, ADR-0078).

Чистый модуль: на входе готовые параметры в мм системы здания, на выходе тела для `model_ifc`.
Неизвестную толщину не подбирает. Допущение попадает только в черновик и всегда с вопросом
инженеру; в принятом режиме лестница с допущением отклоняется целиком.
"""

from __future__ import annotations

import math
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Final, Literal, get_args

from app.services.model_ifc import (
    MIN_DEPTH_MM,
    FaceSetGeometry,
    ModelSolid,
    Point,
    prepare_solid,
)

if TYPE_CHECKING:
    from app.contracts.cad_slab_preview import CadStairRead

FlightRole = Literal["lower", "upper", "single"]

SKILL_ASSUMPTION: Final = "skill_assumption"
# Те же источники, что в контрактах ядра IFC: приложение каталог `tools` не импортирует.
RESOLUTION_SOURCES: Final = frozenset(
    {"confirmed", "auto_parsed", "ai_resolved", "rule_derived", SKILL_ASSUMPTION}
)
# Обязательные ключи `Quantor_Assumption`; имена совпадают с черновиком ядра IFC.
ASSUMPTION_KEYS: Final = ("SkillId", "RuleId", "PackageSha256", "QuestionForEngineer")
SKILL_ID: Final = "cad_stairs_ifc"
RULE_UNCONFIRMED: Final = "stair.geometry_unconfirmed.v1"
RULE_INFERRED_STEPS: Final = "stair.inferred_steps.v1"
RULE_DRAFT_THICKNESS: Final = "stair.draft_thickness.v1"
RULE_PREVIEW: Final = "stair.cad_preview.v1"
# Хеш пакета не выдумываем: его отсутствие видно и в файле, и в предупреждениях.
PACKAGE_UNSPECIFIED: Final = "не указан"
PREVIEW_QUESTION: Final = (
    "Подтвердите по разрезу лестницы число ступеней, отметку площадки и толщины маршей и площадки."
)
LEVEL_TOLERANCE_MM: Final = 1.0


def _require_text(name: str, *values: str) -> None:
    if any(not value.strip() for value in values):
        raise ValueError(f"{name}: пустая строка")


def _require_source(source: str) -> None:
    if source not in RESOLUTION_SOURCES:
        raise ValueError(f"resolution_source: недопустимое значение {source!r}")


def _require_sha256(value: str) -> None:
    if re.fullmatch(r"[0-9a-f]{64}", value) is None:
        raise ValueError("хеш пакета правил: нужны 64 строчных шестнадцатеричных знака")


def _require_finite(name: str, *values: float) -> None:
    if not all(math.isfinite(value) for value in values):
        raise ValueError(f"{name}: число должно быть конечным")


def _checked_thickness(value: float | None, name: str) -> float:
    if value is None:
        raise ValueError(f"{name}: толщина не задана")
    if not math.isfinite(value) or value < MIN_DEPTH_MM:
        raise ValueError(f"{name}: толщина должна быть не меньше {MIN_DEPTH_MM} мм")
    return value


@dataclass(frozen=True)
class StairFlightSpec:
    """Прямой марш. Начало и конец - середины первого и последнего рёбер в сторону подъёма.

    `z_bottom_mm` - верх пола перед первым подступенком, `z_top_mm` - верх пола после последнего.
    Проступей столько же, сколько подступенков, или на одну меньше: тогда последний
    подступенок - торец площадки или плиты и в тело марша не входит.
    """

    flight_id: str
    role: FlightRole
    start_xy_mm: tuple[float, float]
    end_xy_mm: tuple[float, float]
    z_bottom_mm: float
    z_top_mm: float
    width_mm: float
    riser_count: int
    tread_count: int
    thickness_mm: float | None = None
    inferred_step_indices: tuple[int, ...] = ()
    resolution_source: str = SKILL_ASSUMPTION

    def __post_init__(self) -> None:
        _require_text("flight_id", self.flight_id)
        _require_source(self.resolution_source)
        if self.role not in get_args(FlightRole):
            raise ValueError(f"role: недопустимое значение {self.role!r}")
        if any(not 0 <= index < self.riser_count for index in self.inferred_step_indices):
            raise ValueError("inferred_step_indices: номер вне марша")


@dataclass(frozen=True)
class StairLandingSpec:
    landing_id: str
    shell_mm: tuple[tuple[float, float], ...]
    z_top_mm: float
    thickness_mm: float | None = None
    resolution_source: str = SKILL_ASSUMPTION

    def __post_init__(self) -> None:
        _require_text("landing_id", self.landing_id)
        _require_source(self.resolution_source)


@dataclass(frozen=True)
class StairAssemblySpec:
    """Лестница между двумя этажами. Ключи `assumptions` - как в `Quantor_Assumption`."""

    stair_id: str
    building_key: str
    storey_key: str
    from_storey_key: str
    to_storey_key: str
    z_bottom_mm: float
    z_top_mm: float
    flights: tuple[StairFlightSpec, ...]
    landings: tuple[StairLandingSpec, ...]
    slab_opening_verified: bool
    accepted: bool
    resolution_source: str
    assumptions: tuple[dict[str, str], ...] = ()
    rule_package_sha256: str | None = None

    def __post_init__(self) -> None:
        _require_text("stair_id", self.stair_id)
        _require_text("ключ здания или этажа", self.building_key, self.storey_key)
        _require_text("ключ этажа", self.from_storey_key, self.to_storey_key)
        _require_source(self.resolution_source)
        _require_finite("отметки лестницы", self.z_bottom_mm, self.z_top_mm)
        if self.z_top_mm <= self.z_bottom_mm:
            raise ValueError("верх лестницы должен быть выше низа")
        ids = [f.flight_id for f in self.flights] + [p.landing_id for p in self.landings]
        if len(set(ids)) != len(ids):
            raise ValueError("ключи маршей и площадок лестницы повторяются")
        if self.rule_package_sha256 is not None:
            _require_sha256(self.rule_package_sha256)
        for item in self.assumptions:
            for name in ("SkillId", "RuleId", "QuestionForEngineer"):
                _require_text(f"assumptions.{name}", item.get(name, ""))
            if "PackageSha256" in item:
                _require_sha256(item["PackageSha256"])


@dataclass(frozen=True)
class StairBuildResult:
    """Причины - коды: `код` для лестницы целиком, `код:ключ` для марша или площадки."""

    solids: tuple[ModelSolid, ...]
    complete: bool
    skipped_reasons: tuple[str, ...]
    warnings: tuple[str, ...]
    is_draft: bool


@dataclass(frozen=True)
class _FlightShape:
    direction: Point
    going: float
    rise: float
    # Толщина плиты марша по вертикали: на столько тело опускается ниже первого подступенка.
    drop: float


def _flight_shape(flight: StairFlightSpec) -> _FlightShape:
    name = f"марш {flight.flight_id}"
    thickness = _checked_thickness(flight.thickness_mm, name)
    _require_finite(
        name,
        *flight.start_xy_mm,
        *flight.end_xy_mm,
        flight.z_bottom_mm,
        flight.z_top_mm,
        flight.width_mm,
    )
    if flight.width_mm < MIN_DEPTH_MM:
        raise ValueError(f"{name}: ширина должна быть положительной")
    if flight.z_top_mm <= flight.z_bottom_mm:
        raise ValueError(f"{name}: верх должен быть выше низа")
    if flight.tread_count < 1 or flight.riser_count - flight.tread_count not in (0, 1):
        raise ValueError(f"{name}: число проступей не согласовано с числом подступенков")
    dx = flight.end_xy_mm[0] - flight.start_xy_mm[0]
    dy = flight.end_xy_mm[1] - flight.start_xy_mm[1]
    length = math.hypot(dx, dy)
    if length < MIN_DEPTH_MM:
        raise ValueError(f"{name}: начало и конец совпадают")
    going = length / flight.tread_count
    rise = (flight.z_top_mm - flight.z_bottom_mm) / flight.riser_count
    drop = round(thickness * math.hypot(1.0, rise / going), 3)
    return _FlightShape((dx / length, dy / length), going, rise, drop)


def _grid(value: float) -> float:
    """До 0,001 мм, как в файле. Прибавление нуля убирает отрицательный ноль."""
    return round(value, 3) + 0.0


def build_flight_faceset(flight: StairFlightSpec) -> FaceSetGeometry:
    """Ступенчатый марш с наклонным низом. X и Y от начала здания, Z от низа тела.

    Толщина - расстояние по нормали от наклонного низа до внутренних углов ступеней.
    """
    shape = _flight_shape(flight)
    count = flight.tread_count
    # Продольный профиль (вдоль подъёма, высота) против часовой стрелки: низ, затем ступени.
    profile = [(0.0, 0.0), (count * shape.going, count * shape.rise)]
    for step in range(count, 0, -1):
        top = step * shape.rise + shape.drop
        profile.extend([(step * shape.going, top), ((step - 1) * shape.going, top)])

    ux, uy = shape.direction
    x0, y0 = flight.start_xy_mm
    half = flight.width_mm / 2
    # Сначала все точки правого борта по ходу подъёма, затем левого.
    coords = tuple(
        (
            _grid(x0 + ux * along - uy * across),
            _grid(y0 + uy * along + ux * across),
            _grid(height),
        )
        for across in (-half, half)
        for along, height in profile
    )
    size = len(profile)
    right = tuple(range(1, size + 1))
    left = tuple(range(2 * size, size, -1))
    bands = tuple(
        (following, current, current + size, following + size)
        for current, following in zip(right, (*right[1:], right[0]), strict=True)
    )
    return FaceSetGeometry(coord_list=coords, faces=(right, left, *bands))


def _assumption(rule: str, question: str, package: str) -> dict[str, str]:
    return dict(zip(ASSUMPTION_KEYS, (SKILL_ID, rule, package, question), strict=True))


def _properties(items: Sequence[Mapping[str, str]]) -> dict[str, object] | None:
    """Один набор на тело: при нескольких допущениях порядок значений одинаков во всех полях."""
    if not items:
        return None
    extra = sorted({name for item in items for name in item} - set(ASSUMPTION_KEYS))
    names = (*ASSUMPTION_KEYS, *extra)
    if len(items) == 1:
        return {name: items[0][name] for name in names}
    return {name: [item.get(name, "") for item in items] for name in names}


def _accepted_barriers(stair: StairAssemblySpec) -> tuple[str, ...]:
    """Почему лестницу нельзя записать в принятую модель. Пусто - можно."""
    reasons: list[str] = []
    if not stair.accepted:
        reasons.append("stair_not_accepted")
    if stair.resolution_source == SKILL_ASSUMPTION:
        reasons.append("stair_skill_assumption")
    if stair.assumptions:
        reasons.append("stair_has_assumptions")
    for flight in stair.flights:
        if flight.thickness_mm is None:
            reasons.append(f"thickness_missing:{flight.flight_id}")
        if flight.inferred_step_indices:
            reasons.append(f"inferred_steps:{flight.flight_id}")
        if flight.resolution_source == SKILL_ASSUMPTION:
            reasons.append(f"skill_assumption:{flight.flight_id}")
    for landing in stair.landings:
        if landing.thickness_mm is None:
            reasons.append(f"thickness_missing:{landing.landing_id}")
        if landing.resolution_source == SKILL_ASSUMPTION:
            reasons.append(f"skill_assumption:{landing.landing_id}")
    return tuple(reasons)


def _flight_solid(
    stair: StairAssemblySpec, flight: StairFlightSpec, items: Sequence[Mapping[str, str]]
) -> ModelSolid:
    mesh = build_flight_faceset(flight)
    bottom = flight.z_bottom_mm - _flight_shape(flight).drop
    return ModelSolid(
        key=f"{stair.stair_id}/{flight.flight_id}",
        kind="stair_flight",
        shell=(),
        z_bottom=bottom,
        z_top=bottom + max(z for _, _, z in mesh.coord_list),
        props={
            "Источник": flight.resolution_source,
            "Толщина, мм": f"{flight.thickness_mm:g}",
            "Подступенков": str(flight.riser_count),
            "Проступей": str(flight.tread_count),
        },
        mesh=mesh,
        parent_key=stair.stair_id,
        assumption_properties=_properties(items),
    )


def _landing_solid(
    stair: StairAssemblySpec, landing: StairLandingSpec, items: Sequence[Mapping[str, str]]
) -> ModelSolid:
    thickness = _checked_thickness(landing.thickness_mm, f"площадка {landing.landing_id}")
    solid = ModelSolid(
        key=f"{stair.stair_id}/{landing.landing_id}",
        kind="stair_landing",
        shell=landing.shell_mm,
        z_bottom=landing.z_top_mm - thickness,
        z_top=landing.z_top_mm,
        props={"Источник": landing.resolution_source, "Толщина, мм": f"{thickness:g}"},
        parent_key=stair.stair_id,
        assumption_properties=_properties(items),
    )
    # Негодный контур - ошибка здесь, а не посреди записи файла.
    prepare_solid(solid, 0.0)
    return solid


def _levels_match(stair: StairAssemblySpec) -> bool:
    bottom = min(flight.z_bottom_mm for flight in stair.flights)
    top = max(flight.z_top_mm for flight in stair.flights)
    return (
        abs(bottom - stair.z_bottom_mm) <= LEVEL_TOLERANCE_MM
        and abs(top - stair.z_top_mm) <= LEVEL_TOLERANCE_MM
    )


def build_stair_solids(
    stair: StairAssemblySpec,
    *,
    draft_mode: bool = False,
    draft_thickness_mm: float | None = None,
) -> StairBuildResult:
    """Лестница без своей геометрии, её марши и площадки.

    `draft_thickness_mm` действует только в черновике и только там, где толщина не задана.
    Негодные числа (толщина <= 0, вырожденный контур) - `ValueError`, а не пропуск.
    """
    if draft_thickness_mm is not None:
        _checked_thickness(draft_thickness_mm, "draft_thickness_mm")
    warnings = [] if stair.slab_opening_verified else ["slab_opening_unverified"]
    reasons: tuple[str, ...] = () if stair.flights else ("stair_empty",)
    if not reasons and not draft_mode:
        reasons = _accepted_barriers(stair)
    if reasons:
        return StairBuildResult((), False, reasons, tuple(warnings), draft_mode)

    package = stair.rule_package_sha256 or PACKAGE_UNSPECIFIED
    whole = _assumption(
        RULE_UNCONFIRMED,
        f"Подтвердите геометрию и отметки лестницы {stair.stair_id}.",
        package,
    )
    # Допущение лестницы относится и ко всем её частям.
    shared: list[Mapping[str, str]] = [{"PackageSha256": package, **i} for i in stair.assumptions]
    if not shared and (not stair.accepted or stair.resolution_source == SKILL_ASSUMPTION):
        shared.append(whole)

    def assumed(
        name: str, source: str, inferred: Sequence[int], *, drafted: bool
    ) -> list[Mapping[str, str]]:
        items = list(shared)
        if source == SKILL_ASSUMPTION and not items:
            items.append(_assumption(RULE_UNCONFIRMED, f"Подтвердите геометрию: {name}.", package))
        if inferred:
            steps = ", ".join(str(index + 1) for index in inferred)
            question = f"Подтвердите восстановленные ступени {steps}: {name}."
            items.append(_assumption(RULE_INFERRED_STEPS, question, package))
        if drafted:
            question = f"Какая толщина: {name}? В черновике принято {draft_thickness_mm:g} мм."
            items.append(_assumption(RULE_DRAFT_THICKNESS, question, package))
        return items

    parts: list[ModelSolid] = []
    skipped: list[str] = []
    for flight in stair.flights:
        drafted = flight.thickness_mm is None
        if drafted and draft_thickness_mm is None:
            skipped.append(f"thickness_missing:{flight.flight_id}")
            continue
        items = assumed(
            f"марш {flight.flight_id}",
            flight.resolution_source,
            flight.inferred_step_indices,
            drafted=drafted,
        )
        ready = replace(flight, thickness_mm=draft_thickness_mm) if drafted else flight
        parts.append(_flight_solid(stair, ready, items))
    for landing in stair.landings:
        drafted = landing.thickness_mm is None
        if drafted and draft_thickness_mm is None:
            skipped.append(f"thickness_missing:{landing.landing_id}")
            continue
        items = assumed(
            f"площадка {landing.landing_id}", landing.resolution_source, (), drafted=drafted
        )
        slab = replace(landing, thickness_mm=draft_thickness_mm) if drafted else landing
        parts.append(_landing_solid(stair, slab, items))
    if not parts:
        return StairBuildResult((), False, tuple(skipped), tuple(warnings), draft_mode)

    has_assumptions = any(part.assumption_properties is not None for part in parts)
    if has_assumptions and not shared:
        shared.append(whole)
    if any(item["PackageSha256"] == PACKAGE_UNSPECIFIED for item in shared):
        warnings.append("rule_package_unspecified")
    levels_match = _levels_match(stair)
    if not levels_match:
        warnings.append("flight_levels_mismatch")
    aggregate = ModelSolid(
        key=stair.stair_id,
        kind="stair",
        shell=(),
        z_bottom=stair.z_bottom_mm,
        z_top=stair.z_top_mm,
        props={
            "Источник": stair.resolution_source,
            "Принято": stair.accepted,
            "С этажа": stair.from_storey_key,
            "На этаж": stair.to_storey_key,
            "Проём в плите проверен": stair.slab_opening_verified,
        },
        assumption_properties=_properties(shared),
    )
    return StairBuildResult(
        solids=(aggregate, *parts),
        complete=not draft_mode and levels_match,
        skipped_reasons=tuple(skipped),
        warnings=tuple(warnings),
        is_draft=draft_mode,
    )


def _mm(point: Point) -> Point:
    return _grid(point[0] * 1000), _grid(point[1] * 1000)


def _preview_flight(
    role: Literal["lower", "upper"],
    rows: Sequence[tuple[Point, Point]],
    z_bottom: float,
    z_top: float,
    inferred: tuple[int, ...],
) -> StairFlightSpec:
    if len(rows) < 2:
        raise ValueError(f"марш {role}: нужны хотя бы два ребра ступеней")
    (a, b), (c, d) = rows[0], rows[-1]
    return StairFlightSpec(
        flight_id=role,
        role=role,
        start_xy_mm=_mm(((a[0] + b[0]) / 2, (a[1] + b[1]) / 2)),
        end_xy_mm=_mm(((c[0] + d[0]) / 2, (c[1] + d[1]) / 2)),
        z_bottom_mm=z_bottom,
        z_top_mm=z_top,
        width_mm=_grid(math.dist(a, b) * 1000),
        riser_count=len(rows),
        tread_count=len(rows) - 1,
        inferred_step_indices=inferred,
    )


def stair_from_cad_preview(
    preview: CadStairRead,
    *,
    stair_id: str,
    building_key: str,
    storey_key: str,
    from_storey_key: str,
    to_storey_key: str,
    z_bottom_mm: float,
    question_for_engineer: str = PREVIEW_QUESTION,
    rule_package_sha256: str | None = None,
) -> StairAssemblySpec:
    """Пробная лестница CAD в параметры черновика. Принятой не бывает, толщин в ней нет.

    `z_bottom_mm` - верх нижней плиты: в `CadStairRead` есть только верхняя отметка.
    Подъёмы равные, как в просмотре.
    """
    _require_text("question_for_engineer", question_for_engineer)
    risers = len(preview.lower_m) + len(preview.upper_m)
    if not risers:
        raise ValueError("в пробной лестнице нет ступеней")
    rise = (preview.top_mm - z_bottom_mm) / risers
    middle = _grid(z_bottom_mm + rise * len(preview.lower_m))
    assumption = {
        "SkillId": SKILL_ID,
        "RuleId": RULE_PREVIEW,
        "QuestionForEngineer": question_for_engineer,
    }
    return StairAssemblySpec(
        stair_id=stair_id,
        building_key=building_key,
        storey_key=storey_key,
        from_storey_key=from_storey_key,
        to_storey_key=to_storey_key,
        z_bottom_mm=z_bottom_mm,
        z_top_mm=preview.top_mm,
        flights=(
            _preview_flight("lower", preview.lower_m, z_bottom_mm, middle, tuple(preview.inferred)),
            _preview_flight("upper", preview.upper_m, middle, preview.top_mm, ()),
        ),
        landings=(
            StairLandingSpec(
                landing_id="landing",
                shell_mm=tuple(_mm(point) for point in preview.landing_m),
                z_top_mm=middle,
            ),
        ),
        slab_opening_verified=False,
        accepted=False,
        resolution_source=SKILL_ASSUMPTION,
        assumptions=(assumption,),
        rule_package_sha256=rule_package_sha256,
    )
