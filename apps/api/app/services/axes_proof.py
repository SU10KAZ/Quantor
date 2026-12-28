"""Доказана ли готовая посадка подтверждёнными осями (`confirmed`, cad_walls v1.37).

Место этажей, корпусов и чертежей ищут `cad_building3d`, `cad_building3d_grid` и `model_sheets` - по
всем осям листа. Здесь место не ищется и не меняется: у найденной посадки смотрится, легли ли друг
на друга оси, которые движок подтвердил линией на обоих листах. По признаку автоматика заменяет
монолит АР монолитом КР, поэтому сомнение - всегда не `True`.

- `True` - не меньше `MIN_LINES` общих подтверждённых осей в каждом из двух направлений, все общие
  оси (и неподтверждённые) - в пределах `MAX_RESIDUAL_MM`, и столько же, сложенное по цепочке опор
  до эталона, остаётся на краю ставимого плана (все звенья - на этом краю);
- `False` - осей мало, хоть одна разошлась, край не удержан или неизвестен (NaN, нулевой габарит),
  или в цепочке есть `False`;
- `None` - у листа нет поля `confirmed` (прежний прогон) или место дали не оси: ручная привязка,
  монолит, координация ИИ.

Марка без номера секции («1», «А») повторяется у типовых секций: место здания и чертежа, а также
этажа, у которого в заголовке нет корпуса или секции, она не доказывает (`NUMBERED_LABEL`).
"""

from __future__ import annotations

import dataclasses
import functools
import itertools
import math
import re
from collections.abc import Callable, Hashable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Final, TypeGuard

from app.contracts.cad_building3d import CadBuilding3dFloorRead
from app.services.cad_project_levels import corps_key
from app.services.cad_site_cores import transform_point

if TYPE_CHECKING:
    from app.services.cad_building3d import BuiltFloor, GroupPlacement

Point = tuple[float, float]

MIN_LINES: Final = 3
# Допустимый уход оси и края плана, мм.
MAX_RESIDUAL_MM: Final = 25.0
# Запас на неточность прямой по трём-шести осям, стандартных ошибок.
ERRORS: Final = 2
# Меньший угол между направлениями место не задаёт: ошибка вдоль осей растёт как 1/sin угла
# (20° - втрое).
MIN_TURN_DEG: Final = 20.0
# Оси одного направления: столько набегает от округления углов косых осей.
PARALLEL_DEG: Final = 1.0
# Этажи на одной отметке и касание соседних зданий (общая стена, свес), мм.
SAME_LEVEL_MM: Final = 300
TOUCH_MM: Final = 1000
# Марка с номером секции («15.1», «2-А»). Дробь («7/1») не годится: ею пишут и дополнительные оси.
NUMBERED_LABEL: Final = re.compile(r"\d{1,2}[.\-]")


@dataclass(frozen=True, slots=True)
class Line:
    """Ось как прямая через две точки."""

    label: str
    p: Point
    q: Point
    confirmed: bool = True

    @property
    def angle(self) -> float:
        return math.degrees(math.atan2(self.q[1] - self.p[1], self.q[0] - self.p[0]))

    def moved(self, place: Callable[[float, float], Point]) -> Line:
        return dataclasses.replace(self, p=place(*self.p), q=place(*self.q))

    def gap(self, other: Line) -> float:
        """Наибольшее расстояние от точек другой оси до этой прямой."""
        dx, dy = self.q[0] - self.p[0], self.q[1] - self.p[1]
        return max(
            abs((x - self.p[0]) * dy - (y - self.p[1]) * dx) / math.hypot(dx, dy)
            for x, y in (other.p, other.q)
        )

    def across(self, along: Point, s: float) -> float:
        """Положение поперёк направления `along` в точке `s` вдоль него."""
        ux, uy = along
        dx, dy = self.q[0] - self.p[0], self.q[1] - self.p[1]
        run = s - (self.p[0] * ux + self.p[1] * uy)
        slope = (dy * ux - dx * uy) / (dx * ux + dy * uy)
        return self.p[1] * ux - self.p[0] * uy + run * slope


@dataclass(frozen=True, slots=True)
class Plan:
    """Оси листа и углы габарита плана (оси и стены)."""

    lines: tuple[Line, ...]
    corners: tuple[Point, ...]

    def moved(self, place: Callable[[float, float], Point]) -> Plan:
        return Plan(
            tuple(line.moved(place) for line in self.lines),
            tuple(place(*corner) for corner in self.corners),
        )

    def seated(self, rotation: float, offset: Point) -> Plan:
        return self.moved(lambda x, y: transform_point(x, y, rotation, *offset))


def turn(a: float, b: float) -> float:
    """Угол между направлениями прямых, градусы 0…90."""
    return abs((a - b + 90.0) % 180.0 - 90.0)


def two_directions(rows: Iterable[tuple[float, Hashable]], minimum: int) -> bool:
    """Есть ли два направления под углом от `MIN_TURN_DEG`, в каждом - от `minimum` разных осей."""
    rows = list(rows)
    strong = [
        angle
        for angle in {angle for angle, _key in rows}
        if len({key for other, key in rows if turn(angle, other) <= PARALLEL_DEG}) >= minimum
    ]
    return any(turn(a, b) >= MIN_TURN_DEG for a in strong for b in strong)


def _number(value: Any) -> TypeGuard[int | float]:
    return isinstance(value, int | float) and not isinstance(value, bool) and math.isfinite(value)


def sheet_lines(raw_walls: Any) -> tuple[Line, ...] | None:
    """Оси walls.json на странице (pt, Y вниз); поля `confirmed` нет хоть у одной - `None`."""
    from app.services.model_sheets import normalize_label  # круговой импорт

    block = raw_walls.get("axes") if isinstance(raw_walls, dict) else None
    items = block.get("items") if isinstance(block, dict) else None
    rows = [i for i in items if isinstance(i, dict)] if isinstance(items, list) else []
    if not rows or not all(isinstance(row.get("confirmed"), bool) for row in rows):
        return None
    lines: list[Line] = []
    for row in rows:
        label = row.get("label")
        if not isinstance(label, str) or not label.strip():
            continue
        orient, pos, point = row.get("orient"), row.get("pos_pt"), row.get("point_pt")
        if orient == "vertical" and _number(pos):
            p, q = (float(pos), 0.0), (float(pos), 1.0)
        elif orient == "horizontal" and _number(pos):
            p, q = (0.0, float(pos)), (1.0, float(pos))
        elif (
            orient == "oblique"
            and _number(row.get("angle_deg"))
            and isinstance(point, list)
            and len(point) == 2
            and all(_number(v) for v in point)
        ):
            angle = math.radians(row["angle_deg"])
            x, y = float(point[0]), float(point[1])
            p, q = (x, y), (x + math.cos(angle), y + math.sin(angle))
        else:
            continue
        lines.append(Line(normalize_label(label), p, q, row["confirmed"]))
    return tuple(lines)


def _sized(bbox: Sequence[float]) -> bool:
    """Есть ли у габарита размер: NaN, бесконечность, точка и отрезок краем плана не служат."""
    return all(map(math.isfinite, bbox)) and bbox[0] < bbox[2] and bbox[1] < bbox[3]


def plan(lines: Sequence[Line], bbox: Sequence[float] | None) -> Plan:
    """Габарит - по стенам (`bbox`) и осям вместе: у прямой оси значима одна координата.

    Габарита стен нет (`None`) - край по осям; он прочитан, но негоден - углов нет вовсе, и место
    такого плана не доказывается."""
    if bbox is not None and not _sized(bbox):
        return Plan(tuple(lines), ())
    xs = [line.p[0] for line in lines if turn(line.angle, 0.0) > PARALLEL_DEG]
    ys = [line.p[1] for line in lines if turn(line.angle, 90.0) > PARALLEL_DEG]
    if bbox is not None:
        xs += [bbox[0], bbox[2]]
        ys += [bbox[1], bbox[3]]
    corners = (
        tuple((x, y) for x in {min(xs), max(xs)} for y in {min(ys), max(ys)}) if xs and ys else ()
    )
    return Plan(tuple(lines), corners)


def _edge_error(rows: Sequence[tuple[float, float]], ends: Sequence[float]) -> float:
    """Ошибка на краях плана: прямая по невязкам (сдвиг и масштаб) и запас на её неточность.

    Строка - место оси и её невязка."""
    n = len(rows)
    mean = sum(at for at, _gap in rows) / n
    middle = sum(gap for _at, gap in rows) / n
    spread = sum((at - mean) ** 2 for at, _gap in rows)
    slope = sum((at - mean) * gap for at, gap in rows) / spread
    noise = sum((gap - middle - slope * (at - mean)) ** 2 for at, gap in rows) / (n - 2)
    return max(
        abs(middle + slope * (end - mean))
        + ERRORS * math.sqrt(noise * (1 / n + (end - mean) ** 2 / spread))
        for end in ends
    )


def _edge_drift(axes: Sequence[tuple[Line, Line]], corners: Sequence[Point]) -> float:
    """Уход края плана по осям одного направления, мм.

    Невязки берутся на обоих концах плана вдоль осей: так виден и перекос."""
    angle = math.radians(axes[0][1].angle)
    along = (math.cos(angle), math.sin(angle))
    s = [x * along[0] + y * along[1] for x, y in corners]
    t = [y * along[0] - x * along[1] for x, y in corners]
    worst = 0.0
    for end in (min(s), max(s)):
        places = [(ours.across(along, end), base.across(along, end)) for ours, base in axes]
        rows = [(base, ours - base) for ours, base in places]
        worst = max(worst, _edge_error(rows, (min(t), max(t))))
    return worst


def drift(
    ours: Plan | None, base: Plan | None, counts: Callable[[str], bool] = lambda _label: True
) -> float | None:
    """Уход края нашего листа от опоры (мм) по осям двух листов, уже поставленных в одну систему;
    место не доказано - бесконечность. `counts` - какие марки доказывают место; разойтись не должна
    ни одна."""
    if ours is None or base is None:
        return None
    if not ours.corners or not all(math.isfinite(v) for corner in ours.corners for v in corner):
        return math.inf
    theirs: dict[str, list[Line]] = {}
    for line in base.lines:
        theirs.setdefault(line.label, []).append(line)
    found: list[tuple[Line, Line]] = []
    crossed: set[str] = set()
    for line in ours.lines:
        for other in theirs.get(line.label, ()):
            angle, both = turn(line.angle, other.angle), line.confirmed and other.confirmed
            if angle > PARALLEL_DEG:
                if both or angle < MIN_TURN_DEG:
                    return math.inf
                crossed.add(line.label)
            elif line.gap(other) > MAX_RESIDUAL_MM:
                return math.inf
            elif both:
                found.append((line, other))
    # Марка поперёк терпима, только если сама ось подтверждена и сошлась: это кружок сечения или
    # узла на том же листе («3.В» под «Сечением 3-3»).
    if crossed - {line.label for line, _other in found}:
        return math.inf
    # Две марки на одной прямой - одна ось: остаётся та, что разошлась сильнее.
    axes: list[tuple[Line, Line]] = []
    for line, other in sorted(found, key=lambda pair: -pair[0].gap(pair[1])):
        if counts(line.label) and not any(
            turn(line.angle, axis.angle) <= PARALLEL_DEG and axis.gap(line) <= 2 * MAX_RESIDUAL_MM
            for axis, _other in axes
        ):
            axes.append((line, other))
    angles = [line.angle for line, _other in axes]
    if not two_directions(zip(angles, itertools.count()), MIN_LINES):
        return math.inf
    # Семейство каждой оси; одинаковые - один раз.
    families = {
        tuple(i for i, other in enumerate(angles) if turn(angle, other) <= PARALLEL_DEG)
        for angle in angles
    }
    return max(
        _edge_drift([axes[i] for i in family], ours.corners)
        for family in families
        if len(family) >= MIN_LINES
    )


def _within(found: float | None) -> bool | None:
    return None if found is None else found <= MAX_RESIDUAL_MM


def proven(
    ours: Plan | None, base: Plan | None, counts: Callable[[str], bool] = lambda _label: True
) -> bool | None:
    """Сошлись ли оси двух сторон и держат ли они край нашего плана."""
    return _within(drift(ours, base, counts))


def numbered(label: str) -> bool:
    return NUMBERED_LABEL.match(label) is not None


def _attribution(floor: CadBuilding3dFloorRead, reference: CadBuilding3dFloorRead) -> bool | None:
    """Одно ли здание в заголовках листа и эталона; корпус или секция не названы - `None`."""
    pairs = ((floor.corps, reference.corps), (floor.section, reference.section))
    keys = [(corps_key(a), corps_key(b)) for a, b in pairs]
    if any(a and b and a != b for a, b in keys):
        return False
    return True if all(a and b for a, b in keys) else None


def _overlapping(
    boxes: Mapping[str, Sequence[Plan]],
    levels: Mapping[str, Sequence[float]],
    placements: Mapping[str, GroupPlacement],
) -> set[str]:
    """Здания, занявшие одно место на одних отметках: хотя бы одно из двух стоит не там.

    Диапазоны отметок сравниваются целиком, этаж без отметки - на любой. Подземная часть под
    зданием, которое на ней стоит, не в счёт. По осям неразличимы и остаются как есть: одинокий
    близнец (второго корпуса с теми же марками среди листов нет) и здание целиком над другим.
    """
    spans = {key: (min(z), max(z)) for key, z in levels.items()}

    def beneath(lower: str, upper: str) -> bool:
        below, above = ([z for z in levels[key] if math.isfinite(z)] for key in (lower, upper))
        return (
            placements[upper].anchor_key == lower
            and bool(below and above)
            and min(below) < -SAME_LEVEL_MM
            and max(below) <= min(0.0, *above) + SAME_LEVEL_MM
        )

    def meet(a: Plan, b: Plan) -> bool:
        return all(
            min(max(p[i] for p in a.corners), max(p[i] for p in b.corners))
            - max(min(p[i] for p in a.corners), min(p[i] for p in b.corners))
            > TOUCH_MM
            for i in (0, 1)
        )

    return {
        key
        for pair in itertools.combinations(boxes, 2)
        for key in pair
        if max(spans[one][0] for one in pair) <= min(spans[one][1] for one in pair) + SAME_LEVEL_MM
        and not (beneath(*pair) or beneath(*pair[::-1]))
        and any(meet(a, b) for a in boxes[pair[0]] for b in boxes[pair[1]])
    }


def mark(
    items: Sequence[BuiltFloor],
    floors: Sequence[CadBuilding3dFloorRead],
    placements: Mapping[str, GroupPlacement],
) -> tuple[list[CadBuilding3dFloorRead], dict[str, GroupPlacement]]:
    """Признаки этажей и зданий «Здания» по итоговой посадке: место не меняется.

    `floors` - этажи в системе своей группы, до `apply_placements`. Этаж сверяется с эталоном
    группы, здание - осями эталона с эталоном здания-опоры, а край у него - по всем доказанным
    этажам: эталон бывает меньше их. У постановки по сетке модели опоры нет, а
    переход «модель - объект» сходится лишь в сотнях миллиметров: она не доказана.
    """
    plans = [
        None
        if item.axes.lines is None
        else plan(item.axes.lines, item.floor.bbox).seated(floor.rotation_deg, floor.offset_mm)
        for item, floor in zip(items, floors, strict=True)
    ]
    references: dict[str, tuple[CadBuilding3dFloorRead, Plan | None]] = {}
    # Эталоны, марки, габариты и отметки зданий на объекте; место листа неизвестно - ось `None`.
    anchors: dict[str, Plan | None] = {}
    placed: list[Plan | None] = []
    site: dict[str, dict[str, list[Line | None]]] = {}
    boxes: dict[str, list[Plan]] = {}
    levels: dict[str, list[float]] = {}
    for item, floor, own in zip(items, floors, plans, strict=True):
        key, place = floor.group_key, placements.get(floor.group_key)
        if floor.alignment == "reference":
            references[key] = (floor, own)
        known = place is not None and "none" not in (place.placement, floor.alignment)
        if place is not None and known:
            if own is not None:
                own = own.seated(place.rotation_deg, place.offset_mm)
            if floor.alignment == "reference":
                anchors[key] = own
            box = own
            if item.floor.bbox is not None:
                walls = plan((), item.floor.bbox).seated(floor.rotation_deg, floor.offset_mm)
                box = walls.seated(place.rotation_deg, place.offset_mm)
            if box is not None and box.corners:
                boxes.setdefault(key, []).append(box)
            others = () if item.typical is None else item.typical.others
            heights = [floor.base_z_mm + dz for dz in (0, *(dz for _label, dz in others))]
            levels.setdefault(key, []).extend(
                heights if floor.elevation_known else (-math.inf, math.inf)
            )
        placed.append(own if known else None)
        marks_of = site.setdefault(key, {})
        for line in () if own is None else own.lines:
            marks_of.setdefault(line.label, []).append(line if known else None)
    overlapping = _overlapping(boxes, levels, placements)

    @functools.cache
    def single(key: str, label: str) -> bool:
        """Марка с номером секции, которой нет у других зданий в другом месте."""
        if not numbered(label):
            return False
        here = next((line for line in site[key].get(label, ()) if line is not None), None)
        return not any(
            there is None
            or here is None
            or turn(here.angle, there.angle) > PARALLEL_DEG
            or here.gap(there) > MAX_RESIDUAL_MM
            for other, marks_of in site.items()
            if other != key
            for there in marks_of.get(label, ())
        )

    def floor_mark(floor: CadBuilding3dFloorRead, own: Plan | None) -> bool | None:
        if floor.alignment == "none" or floor.alignment_source == "ai_coordination":
            return None
        reference, base = references.get(floor.group_key, (None, Plan((), ())))
        same = True if reference is None or floor is reference else _attribution(floor, reference)
        if same is None:
            # Без корпуса или секции в заголовке лист мог попасть в чужую группу.
            return proven(own, base, functools.partial(single, floor.group_key))
        found = proven(own, base)
        return found if same or found is None else False

    marks = [floor_mark(floor, own) for floor, own in zip(floors, plans, strict=True)]
    for floor, own, found in zip(floors, placed, marks, strict=True):
        base = anchors.get(floor.group_key)
        if found and own is not None and base is not None:
            anchors[floor.group_key] = Plan(base.lines, base.corners + own.corners)

    def chain(key: str) -> float | None:
        """Уход края здания от эталона площадки по цепочке опор; цикл - не доказано.

        Каждое звено меряется на краю самого здания `key`, а не своего: промежуточное здание бывает
        коротким, и сбитый масштаб на его краю ещё не виден."""
        total, passed = 0.0, set[str]()
        edge = () if (last := anchors.get(key)) is None else last.corners
        while True:
            place, own = placements.get(key), anchors.get(key)
            enough = drift(own, own)
            if place is None or place.placement not in ("reference", "axes") or enough is None:
                return None
            if enough > MAX_RESIDUAL_MM or key in overlapping or key in passed:
                return math.inf
            if place.placement == "reference":
                return total
            if place.anchor_key is None:
                return math.inf
            link = drift(
                own if own is None else Plan(own.lines, edge),
                anchors.get(place.anchor_key),
                functools.partial(single, key),
            )
            if link is None:
                return None
            total += link
            passed.add(key)
            key = place.anchor_key

    return (
        [
            floor.model_copy(update={"alignment_axes_confirmed": found})
            for floor, found in zip(floors, marks, strict=True)
        ],
        {
            key: dataclasses.replace(place, axes_confirmed=_within(chain(key)))
            for key, place in placements.items()
        },
    )
