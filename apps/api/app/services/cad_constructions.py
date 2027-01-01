"""Расчёт величин конструкций по walls.json и данным человека (ADR-0038 п. 3).

Чистые функции без базы и хранилища: на входе разобранный `walls.json`, параметры конструкций и
переопределения высот листа, на выходе конструкции с величинами и итоги по группам. Модель нигде
не участвует; стоимости нет. Не определено — `None`, а не 0: «не определено» не превращается в
молчаливое умолчание.

Формулы (мм, результат в м, м2, м3):

- толщина `t` = переопределение человека, иначе номинал скрипта; номинала нет — `thickness_check`;
- высота `H` = переопределение человека, иначе для внутриквартирной перегородки нужна
  принятая высота маячного ряда; для остальных — высота этажа минус толщина плиты;
  стены санузлов и обстройка шахт маячным рядом не ограничены: у них высота стены листа;
  высота этажа и толщина плиты — переопределение листа, иначе значение из walls.json; нет
  высоты — `height_missing`;
- материал: ввод человека (`props.material`), иначе подсказка из условных обозначений листа, если
  она однозначна (`matched`); props автоматически не заполняются; нет материала при подсказке
  `not_in_legend` или `conflict` — предупреждение `material_check` (на статус не влияет);
- длина = длина оси из walls.json (площадь в плане / измеренная толщина);
- объём = длина x `t` x `H` (по номиналу: штриховка бывает шире номинала) плюс по
  каждой двери конструкции ширина x `t` x max(0, `H` - верх проёма): дверь стоит в разрыве стены
  на плане, и надпроёмная часть в площадь плана не попадает. Монолитная перемычка над дверью
  в кладке или перегородке в объём хозяина не идёт: она отдельная группа итогов (`lintel`);
  дверь без разрыва в стене (`no_data`) надпроёмной части не даёт;
- верх двери или разрыва от базы стены = чистый пол минус база плюс высота проёма;
- площадь стены = длина x `H` плюс по каждой двери ширина x max(0, `H` - верх проёма): это
  поверхность под отделку, монолитная перемычка в ней остаётся;
- монолитные перемычки (`lintel_material == monolith`) над проёмами (двери не `no_data` и разрывы
  `gap`) стен-хозяев не из монолита: объём = площадь контура `lintel` в плане x max(0, высота
  стены хозяина - верх проёма); у монолитного хозяина перемычка уже в его объёме; нет высоты,
  толщины или хозяина — в итог не идёт, считается в `lintels_without_volume`;
- каркасная перегородка ГКЛ (`frame_partition`) меряется площадью: длина и площадь стены как у
  кладки, объём не определён (`None`);
- разрыв (`gap`) с высотой проёма из walls.json v1.9 (`opening_height_mm`) даёт надпроёмную
  часть как дверь: ширина x `t` x max(0, `H` - верх проёма); перемычка на не-монолитном
  хозяине в объём не идёт; происхождение высоты - `sources.gap_opening_height`. Разрыв без высоты
  (старый файл) в объём и площадь не входит и даёт предупреждение `opening_no_data` у несущей
  конструкции и счёт в `unaccounted_gap_openings`;
- окно (`window`, cad_walls v1.12): высота по плану не определяется. Окно без высоты не вычитается
  из кладки, надоконная часть и перемычка не строятся (допущений нет): счёт в
  `unaccounted_gap_openings`, предупреждение листа `window_height_unknown`. Окно с высотой
  (`opening_height_mm`) считается как разрыв с известной высотой. Окно с высотой по ПРИНЯТОМУ виду
  фасада (ADR-0048, `window_heights`) вычитается пустотой `head - sill` (кладка под подоконником
  и над окном остаётся), перемычка над ним - от `head`; вид-кандидат не вычитается;
- плита перекрытия (`floor_slab`; по конструкции на часть плиты листа: `slab`, `slab-N`): площадь
  нетто = контур минус включённые отверстия; толщина = переопределение человека, иначе толщина
  плиты листа; объём = нетто x толщина; нет толщины — `thickness_check`, в итоги не входит.
"""

from __future__ import annotations

import math
import uuid
from collections import defaultdict
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Final

from app.contracts.cad_constructions import (
    CadComputedSourcesRead,
    CadComputedStatus,
    CadConstructionComputedRead,
    CadConstructionGroupRead,
    CadConstructionKind,
    CadConstructionMaterialRead,
    CadConstructionProps,
    CadConstructionRead,
    CadConstructionsSummaryRead,
    CadConstructionWarning,
    CadGroupElement,
    CadHeightBasis,
    CadHeightsRead,
    CadLevelValueRead,
    CadMaterial,
    CadOpeningRead,
    CadPartitionHeightRead,
    CadSheetLevelsRead,
    CadValueSource,
    WallsConstruction,
    WallsDocument,
    WallsHeights,
    WallsOpening,
    WallsPolygon,
)
from app.contracts.cad_floor3d import WallsSlab
from app.services.cad_facade_windows import FacadeWindowHeight

KIND_ORDER: Final[tuple[CadConstructionKind, ...]] = (
    "masonry",
    "monolith_wall",
    "monolith_pylon",
    "monolith_column",
    "frame_partition",
    "floor_slab",
)

_MM2_IN_M2: Final = 1e6
_MM3_IN_M3: Final = 1e9

# Материал монолитной перемычки в итогах: монолит у перемычки определяет движок (`monolith`).
LINTEL_MONOLITH: Final = "monolith"
LINTEL_GROUP_KIND: Final[CadConstructionKind] = "monolith_wall"
LINTEL_GROUP_MATERIAL: Final[CadMaterial] = "monolith_concrete"
# Шаг группы монолита без номинала, мм: все номиналы монолита кратны 10.
MEASURED_GROUP_STEP_MM: Final = 10


def source_of(raw: str) -> CadValueSource | None:
    """Статус из walls.json -> происхождение величины; `missing` и неизвестное — не определено."""
    match raw:
        case "observed":
            return "observed"
        case "derived":
            return "derived"
        case "assumption" | "assumed":
            return "assumption"
        case "manual" | "operator":
            return "manual"
        case "missing" | "":
            return None
    return "derived"


@dataclass(frozen=True, slots=True)
class LevelValue:
    value_mm: int | None
    source: CadValueSource | None
    default_mm: int | None

    def read(self) -> CadLevelValueRead:
        return CadLevelValueRead(
            value_mm=self.value_mm, source=self.source, default_mm=self.default_mm
        )


@dataclass(frozen=True, slots=True)
class EffectiveLevels:
    """Высоты листа после переопределений человека."""

    floor_height: LevelValue
    slab_thickness: LevelValue
    door_height: LevelValue
    wall_height_mm: int | None
    wall_height_source: CadValueSource | None
    elevation_mm: int | None = None
    elevation_source: CadValueSource | None = None
    # Лист разреза, если толщина плиты взята из уровня проекта.
    slab_sheet_ref: str | None = None
    # Верх плиты: отметка листа (из walls.json v1.9 или ручная) минус пирог пола; пирога в файле
    # нет (старый файл) - `None`.
    slab_top_mm: int | None = None
    # Пирог пола (чистый пол - верх плиты) из walls.json; нужен, пока база взята из `slab_top_mm`.
    floor_finish_mm: int | None = None
    # Ручные подоконник и верх окна листа (ADR-0048 п. 5); не заданы - `value_mm = None`.
    window_sill: LevelValue = LevelValue(None, None, None)
    window_head: LevelValue = LevelValue(None, None, None)

    @property
    def base_z_mm(self) -> int:
        """База z этажа (верх плиты): отметка минус пирог, без пирога - отметка листа, иначе 0."""
        if self.slab_top_mm is not None:
            return self.slab_top_mm
        return self.elevation_mm if self.elevation_mm is not None else 0

    @property
    def opening_floor_z_mm(self) -> int:
        """Чистый пол этажа - отсчёт низа проёмов и высоты проёма.

        База взята из верха плиты - прибавляем пирог пола (по умолчанию возвращаемся к отметке
        листа); иначе база и есть отметка.
        """
        if self.slab_top_mm is None:
            return self.base_z_mm
        if self.floor_finish_mm is not None:
            return self.slab_top_mm + self.floor_finish_mm
        return self.elevation_mm if self.elevation_mm is not None else self.slab_top_mm

    def above_opening_mm(self, wall_height_mm: int, opening_height_mm: int) -> int:
        """От верха двери/разрыва до верха стены в тех же отметках, что и 3D этажа."""
        if self.opening_floor_conflict:
            return 0
        head = self.opening_floor_z_mm + opening_height_mm
        return max(0, self.base_z_mm + wall_height_mm - head)

    @property
    def opening_floor_conflict(self) -> bool:
        """Чистый пол не ниже опоры и согласован с заданным пирогом."""
        return self.slab_top_mm is not None and (
            self.opening_floor_z_mm < self.base_z_mm
            or (self.elevation_mm is not None and self.opening_floor_z_mm != self.elevation_mm)
        )


@dataclass(frozen=True, slots=True)
class ProjectSlab:
    """Толщина плиты проекта из разрезов, введённая человеком (ADR-0039 п. 4)."""

    thickness_mm: int
    sheet_ref: str | None


def _level(default: int | None, default_source: str, override: int | None) -> LevelValue:
    if override is not None:
        return LevelValue(override, "manual", default)
    return LevelValue(default, source_of(default_source) if default is not None else None, default)


def _manual_only(override: int | None) -> LevelValue:
    """Величина без значения в walls.json: только ручной ввод листа или «не задано»."""
    return LevelValue(override, "manual" if override is not None else None, None)


def _floor_build_up_mm(heights: WallsHeights) -> int | None:
    """Пирог между отметкой листа и верхом плиты, как его вычел сам файл; не вычитал - `None`."""
    if heights.floor_elevation_mm is None:
        return heights.floor_finish_mm
    if heights.slab_top_elevation_mm is None:
        return None
    return heights.floor_elevation_mm - heights.slab_top_elevation_mm


def effective_levels(
    heights: WallsHeights,
    overrides: CadSheetLevelsRead,
    project_slab: ProjectSlab | None = None,
    *,
    enable_ar_classification: bool = False,
) -> EffectiveLevels:
    """Действующие высоты листа.

    Толщина плиты: переопределение листа, затем уровень проекта (ввод человека), затем walls.json.
    Отметка этажа: переопределение листа, затем walls.json. Ручная отметка - чистый пол (у кровли -
    верх кровли), как отметка листа: верх плиты ниже неё на тот же пирог, что у файла.
    """

    def height_status(status: str) -> str:
        # Допущение в любом из слагаемых высоты стены исключает её из принятого IFC.
        if enable_ar_classification and status in ("norm_assumption", "inferred", "default"):
            return "assumption"
        return status

    floor = _level(
        heights.floor_height_mm, height_status(heights.height_status), overrides.floor_height_mm
    )
    slab_ref: str | None = None
    if overrides.slab_thickness_mm is None and project_slab is not None:
        slab = LevelValue(project_slab.thickness_mm, "manual", heights.slab_thickness_mm)
        slab_ref = project_slab.sheet_ref
    else:
        slab = _level(
            heights.slab_thickness_mm,
            height_status(heights.slab_status),
            overrides.slab_thickness_mm,
        )
    elevation: int | None
    elevation_source: CadValueSource | None
    slab_top: int | None = None
    if overrides.floor_elevation_mm is not None:
        elevation, elevation_source = overrides.floor_elevation_mm, "manual"
        build_up = _floor_build_up_mm(heights)
        slab_top = None if build_up is None else elevation - build_up
    else:
        elevation = heights.floor_elevation_mm
        slab_top = heights.slab_top_elevation_mm if elevation is not None else None
        elevation_source = source_of(heights.elevation_status) if elevation is not None else None
    door = _level(heights.door_height_mm, heights.door_height_status, overrides.door_height_mm)
    wall: int | None = None
    wall_source: CadValueSource | None = None
    if floor.value_mm is not None and slab.value_mm is not None:
        candidate = floor.value_mm - slab.value_mm
        if candidate > 0:
            wall = candidate
            # Ручная высота этажа не подтверждает принятую по умолчанию толщину плиты.
            if "assumption" in (floor.source, slab.source):
                wall_source = "assumption"
            elif floor.source == slab.source == "manual":
                wall_source = "manual"
            else:
                wall_source = "derived"
    return EffectiveLevels(
        floor,
        slab,
        door,
        wall,
        wall_source,
        elevation,
        elevation_source,
        slab_ref,
        slab_top_mm=slab_top,
        floor_finish_mm=heights.floor_finish_mm,
        window_sill=_manual_only(overrides.window_sill_mm),
        window_head=_manual_only(overrides.window_head_mm),
    )


def heights_read(
    heights: WallsHeights,
    levels: EffectiveLevels,
    partition_height: PartitionHeight | None = None,
) -> CadHeightsRead:
    return CadHeightsRead(
        floor_elevation_mm=levels.elevation_mm,
        floor_elevation_source=levels.elevation_source,
        floor_height=levels.floor_height.read(),
        slab_thickness=levels.slab_thickness.read(),
        door_height=levels.door_height.read(),
        window_sill=levels.window_sill.read(),
        window_head=levels.window_head.read(),
        slab_thickness_sheet_ref=levels.slab_sheet_ref,
        wall_height_mm=levels.wall_height_mm,
        wall_height_source=levels.wall_height_source,
        evidence=heights.evidence,
        message=heights.message,
        apartment_partition_height=None if partition_height is None else partition_height.read(),
    )


def _is_monolith_kind(kind: CadConstructionKind) -> bool:
    return kind.startswith("monolith")


def _ring_area_mm2(shell: list[list[float]]) -> float:
    """Площадь многоугольника по формуле шнуровки, мм2."""
    n = len(shell)
    twice = math.fsum(
        shell[i][0] * shell[(i + 1) % n][1] - shell[(i + 1) % n][0] * shell[i][1] for i in range(n)
    )
    return abs(twice) / 2.0


def door_height_mm(opening: WallsOpening, levels: EffectiveLevels) -> int | None:
    """Высота двери: из зоны двери человека (`cad_floor3d.apply_door_zones`), иначе высота листа."""
    if opening.opening_height_status == "manual" and opening.opening_height_mm:
        return opening.opening_height_mm
    return levels.door_height.value_mm


def _door_height_source(
    doors: Sequence[WallsOpening], levels: EffectiveLevels
) -> CadValueSource | None:
    """Источник высоты дверей хозяина; у разных - наименее надёжный."""
    sources = {
        "manual" if o.opening_height_status == "manual" else levels.door_height.source
        for o in doors
    }
    known: list[CadValueSource] = [source for source in sources if source is not None]
    return min(known, key=_SOURCE_RANK.index) if known and len(known) == len(sources) else None


def is_monolith_lintel(opening: WallsOpening) -> bool:
    """Над проёмом монолитная перемычка с контуром в плане."""
    return (
        opening.lintel_material == LINTEL_MONOLITH
        and opening.lintel is not None
        and len(opening.lintel) >= 3
    )


def effective_material(
    construction: WallsConstruction, props: CadConstructionProps
) -> CadConstructionMaterialRead:
    """Материал: ввод человека, иначе однозначная подсказка из условных обозначений (ADR-0040)."""
    hint = construction.material_hint
    status = None if hint is None else hint.status
    if props.material is not None:
        return CadConstructionMaterialRead(
            value=props.material, source="manual", hint_status=status, evidence=[]
        )
    if hint is not None and hint.status == "matched" and hint.value is not None:
        return CadConstructionMaterialRead(
            value=hint.value, source="document", hint_status=status, evidence=hint.evidence
        )
    return CadConstructionMaterialRead(
        value=None, source=None, hint_status=status, evidence=[] if hint is None else hint.evidence
    )


# --------------------------------------------------------------------------- маячный ряд

# Внутриквартирная перегородка: тонкая кладка между помещениями одной квартиры. Её выкладывает
# подрядчик только «маячным рядом» (ПЗ АР), на всю высоту её возводит собственник.
PARTITION_MAX_THICKNESS_MM: Final = 100.0
# Более толстую перегородку нельзя автоматически отнести ни к шахте, ни к маячному ряду.
PARTITION_REVIEW_MAX_MM: Final = 150.0
# Зона «касается» конструкции, если расстояние между контурами не больше этого значения: контуры
# зон идут по внутренним граням стен, перегородка до них не доходит на толщину отделки.
PARTITION_ZONE_REACH_MM: Final = 150.0
# Назначение, заданное человеком, при котором конструкция - не внутриквартирная перегородка.
_NOT_PARTITION_PURPOSES: Final = frozenset({"external", "inter_apartment", "mop", "shaft"})
APARTMENT_ROOM_KIND: Final = "room_apartment"
# Санитарные («мокрые») типы помещений квартиры: перегородка, касающаяся такой зоны, - стена
# санузла из ПГП 80 (ПЗ АР), её возводят на полную высоту, а не маячным рядом.
WET_ROOM_TYPES: Final = frozenset({"bath", "wc"})
# Пробы сторон стены: доли длины каждой длинной грани контура; грань короче порога пробами не
# проверяется (торец и косой срез). Сторона без зон - если большинство проб вне всех зон.
SIDE_PROBE_FRACTIONS: Final = (0.25, 0.5, 0.75)
SIDE_MIN_EDGE_MM: Final = 300.0
# Короткая ниша не отменяет привязку длинной перегородки. При половине открытых
# граней по длине недостаточно данных ни для маячного ряда, ни для обстройки шахты.
UNRESOLVED_SIDE_SHARE: Final = 0.5

WARNING_PARTITION_HEIGHT_UNKNOWN: Final = "apartment_partition_height_unknown"
WARNING_PARTITION_UNRESOLVED: Final = "partition_unresolved"
MESSAGE_PARTITION_UNRESOLVED: Final = (
    "У части тонких стен недостаточно данных о соседних помещениях. "
    "Проверьте границы комнат и назначение стен. До уточнения их площадь, "
    "объём и примыкающие проёмы не учтены."
)
WARNING_APARTMENT_ZONES_MISSING: Final = "apartment_zones_missing"
WARNING_APARTMENT_WITHOUT_FINISH: Final = "apartment_without_finish"
MESSAGE_PARTITION_HEIGHT_UNKNOWN: Final = (
    "Для этого вида нет однозначной высоты маячного ряда. Проверьте корпус и секцию "
    "в «Вопросах к документации» или задайте высоту перегородки вручную. "
    "До уточнения её площадь, объём и примыкающие проёмы не учтены."
)
MESSAGE_APARTMENT_ZONES_MISSING: Final = (
    "На листе нет зон квартир: внутриквартирные перегородки не определены, высота маячного ряда "
    "к ним не применена"
)


@dataclass(frozen=True, slots=True)
class PartitionZone:
    """Зона помещения (квартира или МОП) в мм DXF листа: контур и номер квартиры."""

    kind: str
    apartment_no: str | None
    shell: list[list[float]]
    # Действующий тип помещения (`lift_hall`, `bath`, ...); нужен распознаванию лифтовых дверей и
    # стен санузлов.
    room_type: str | None = None
    bounds: tuple[float, ...] = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        # Один снимок комнаты участвует в сотнях проверок стен и проб сторон.
        object.__setattr__(self, "bounds", tuple(_bbox(self.shell)))


@dataclass(frozen=True, slots=True)
class PartitionHeight:
    """Принятая высота маячного ряда: ответ «Вопросов к документации» и его происхождение."""

    height_mm: int
    # observed - ответ из документа; manual - значение ввёл человек.
    source: CadValueSource
    answer_id: uuid.UUID
    file_name: str | None = None
    page_index: int | None = None
    quote: str | None = None

    def read(self) -> CadPartitionHeightRead:
        return CadPartitionHeightRead(
            height_mm=self.height_mm,
            source=self.source,
            answer_id=self.answer_id,
            file_name=self.file_name,
            page_index=self.page_index,
            quote=self.quote,
        )


FINISHING_WITHOUT: Final = "without_finish"
FINISHING_WITH: Final = "with_finish"


@dataclass(frozen=True, slots=True)
class ApartmentFinishing:
    """Принятый ответ «Отделка квартир»: код (`without_finish` / `with_finish`) и происхождение."""

    code: str
    # observed - ответ из документа; manual - значение ввёл человек.
    source: CadValueSource
    answer_id: uuid.UUID
    file_name: str | None = None
    page_index: int | None = None
    quote: str | None = None

    @property
    def without_finish(self) -> bool:
        return self.code == FINISHING_WITHOUT


@dataclass(frozen=True, slots=True)
class PartitionRule:
    """Класс без числового ответа: полную высоту получают только стены известного назначения."""

    basis: CadHeightBasis

    @property
    def pending(self) -> bool:
        return self.basis in ("apartment_partition", "partition_unresolved")


@dataclass(frozen=True, slots=True)
class PartitionContext:
    """Вход классификации перегородок листа: зоны помещений в мм листа и принятый ответ."""

    zones: Sequence[PartitionZone] = ()
    height: PartitionHeight | None = None
    # Принятая высота проёма двери шахты лифта (LIFT_DOOR_HEIGHT); применяет `cad_lift_openings`.
    lift_door_height: PartitionHeight | None = None
    # Принятый ответ «Отделка квартир» (APARTMENT_FINISHING); нет ответа - ничего не исключается.
    finishing: ApartmentFinishing | None = None


@dataclass(frozen=True, slots=True)
class ConstructionHeight:
    """Высота конструкции с происхождением и основанием."""

    height_mm: int | None
    source: CadValueSource | None
    basis: CadHeightBasis


def construction_height(
    props: CadConstructionProps,
    levels: EffectiveLevels,
    partition_height: PartitionHeight | PartitionRule | None = None,
) -> ConstructionHeight:
    """Высота конструкции: ввод человека, затем маячный ряд, затем высота стены листа.

    Отсутствие основания отличается от установленного класса без ответа о высоте.
    Общая функция расчёта, 3D этажа и перемычек.
    """
    if props.height_override_mm is not None:
        return ConstructionHeight(props.height_override_mm, "manual", "manual")
    if isinstance(partition_height, PartitionRule):
        if partition_height.pending:
            return ConstructionHeight(None, None, partition_height.basis)
        return ConstructionHeight(
            levels.wall_height_mm, levels.wall_height_source, partition_height.basis
        )
    if partition_height is not None:
        return ConstructionHeight(
            partition_height.height_mm, partition_height.source, "apartment_partition"
        )
    return ConstructionHeight(levels.wall_height_mm, levels.wall_height_source, "sheet")


def _cross(o: tuple[float, float], a: tuple[float, float], b: tuple[float, float]) -> float:
    return (a[0] - o[0]) * (b[1] - o[1]) - (a[1] - o[1]) * (b[0] - o[0])


def _point_segment_distance(
    p: tuple[float, float], a: tuple[float, float], b: tuple[float, float]
) -> float:
    dx, dy = b[0] - a[0], b[1] - a[1]
    length2 = dx * dx + dy * dy
    if length2 == 0.0:
        return math.hypot(p[0] - a[0], p[1] - a[1])
    t = max(0.0, min(1.0, ((p[0] - a[0]) * dx + (p[1] - a[1]) * dy) / length2))
    return math.hypot(p[0] - (a[0] + t * dx), p[1] - (a[1] + t * dy))


def _segments_distance(
    a: tuple[float, float], b: tuple[float, float], c: tuple[float, float], d: tuple[float, float]
) -> float:
    if _cross(a, b, c) * _cross(a, b, d) < 0 and _cross(c, d, a) * _cross(c, d, b) < 0:
        return 0.0  # отрезки пересекаются
    return min(
        _point_segment_distance(a, c, d),
        _point_segment_distance(b, c, d),
        _point_segment_distance(c, a, b),
        _point_segment_distance(d, a, b),
    )


def _rings_within(a: list[list[float]], b: list[list[float]], reach: float) -> bool:
    """Расстояние между многоугольниками не больше `reach` (ноль, если они пересекаются)."""
    if len(a) < 3 or len(b) < 3:
        return False
    if _in_ring((a[0][0], a[0][1]), b) or _in_ring((b[0][0], b[0][1]), a):
        return True  # один внутри другого
    for i in range(len(a)):
        p0, p1 = (a[i][0], a[i][1]), (a[(i + 1) % len(a)][0], a[(i + 1) % len(a)][1])
        lo_x, hi_x = min(p0[0], p1[0]) - reach, max(p0[0], p1[0]) + reach
        lo_y, hi_y = min(p0[1], p1[1]) - reach, max(p0[1], p1[1]) + reach
        for j in range(len(b)):
            q0, q1 = (b[j][0], b[j][1]), (b[(j + 1) % len(b)][0], b[(j + 1) % len(b)][1])
            if (
                max(q0[0], q1[0]) < lo_x
                or min(q0[0], q1[0]) > hi_x
                or max(q0[1], q1[1]) < lo_y
                or min(q0[1], q1[1]) > hi_y
            ):
                continue
            if _segments_distance(p0, p1, q0, q1) <= reach:
                return True
    return False


def _touched_zones(shell: list[list[float]], zones: Sequence[PartitionZone]) -> list[PartitionZone]:
    """Зоны, до контура которых от контура конструкции не дальше `PARTITION_ZONE_REACH_MM`."""
    if len(shell) < 3:
        return []
    box = _bbox(shell)
    reach = PARTITION_ZONE_REACH_MM
    touched: list[PartitionZone] = []
    for zone in zones:
        if len(zone.shell) < 3:
            continue
        zone_box = zone.bounds
        if (
            zone_box[2] < box[0] - reach
            or zone_box[0] > box[2] + reach
            or zone_box[3] < box[1] - reach
            or zone_box[1] > box[3] + reach
        ):
            continue
        if _rings_within(shell, zone.shell, reach):
            touched.append(zone)
    return touched


def _point_in_any_zone(point: tuple[float, float], zones: Sequence[PartitionZone]) -> bool:
    x, y = point
    for zone in zones:
        x0, y0, x1, y1 = zone.bounds
        if x0 <= x <= x1 and y0 <= y <= y1 and len(zone.shell) >= 3 and _in_ring(point, zone.shell):
            return True
    return False


_SHAFT_TYPES: Final = frozenset({"shaft", "lift_shaft", "void"})
_ROOM_KINDS: Final = frozenset({APARTMENT_ROOM_KIND, "room_mop", "apartment", "mop"})


def _is_shaft_zone(zone: PartitionZone) -> bool:
    return zone.room_type in _SHAFT_TYPES or zone.kind in _SHAFT_TYPES


def _shaft_side(samples: Sequence[Sequence[PartitionZone]]) -> str | None:
    """Все пробы грани должны принадлежать одной явно размеченной зоне."""
    if not samples or any(len(hits) != 1 for hits in samples):
        return None
    zone = samples[0][0]
    if any(hits[0] is not zone for hits in samples):
        return None
    if _is_shaft_zone(zone):
        return "shaft"
    return "room" if zone.kind in _ROOM_KINDS else None


def _wall_side_coverage(
    shell: list[list[float]],
    zones: Sequence[PartitionZone],
    *,
    check_shaft: bool,
    manual_shaft: bool,
) -> tuple[float, float, bool, bool]:
    """Длины граней с зонами и без них, признаки санузла и обстройки шахты.

    Учитываются длинные грани (не короче `SIDE_MIN_EDGE_MM`); пробы лежат на 150 мм от грани
    наружу, по 25/50/75 % её длины. Грань «без зон» - большинство проб вне всех зон помещений.
    """
    with_zone = 0.0
    without_zone = 0.0
    wet = [zone for zone in zones if zone.room_type in WET_ROOM_TYPES]
    wet_face = False
    faces: list[tuple[float, float, str | None]] = []
    n = len(shell)
    for i in range(n):
        ax, ay = shell[i][0], shell[i][1]
        bx, by = shell[(i + 1) % n][0], shell[(i + 1) % n][1]
        length = math.hypot(bx - ax, by - ay)
        if length < SIDE_MIN_EDGE_MM:
            continue
        nx, ny = -(by - ay) / length, (bx - ax) / length
        mid = ((ax + bx) / 2, (ay + by) / 2)
        if _in_ring((mid[0] + nx, mid[1] + ny), shell):
            nx, ny = -nx, -ny  # нормаль смотрит внутрь контура - разворачиваем наружу
        probes = [
            (
                ax + (bx - ax) * fraction + nx * PARTITION_ZONE_REACH_MM,
                ay + (by - ay) * fraction + ny * PARTITION_ZONE_REACH_MM,
            )
            for fraction in SIDE_PROBE_FRACTIONS
        ]
        if check_shaft:
            samples = [[zone for zone in zones if _in_ring(probe, zone.shell)] for probe in probes]
            faces.append((nx, ny, _shaft_side(samples)))
            empty = sum(not hits for hits in samples)
        else:
            empty = sum(1 for probe in probes if not _point_in_any_zone(probe, zones))
        if empty * 2 > len(probes):
            without_zone += length
        else:
            with_zone += length
            # Касание углом или торцом не распространяет полную высоту санузла
            # на весь участок. Большинство проб должно принадлежать одной зоне.
            if not wet_face:
                wet_face = any(
                    sum(_in_ring(probe, zone.shell) for probe in probes) * 2 > len(probes)
                    for zone in wet
                )
    # Открытая ниша, торец и частичная разметка не доказывают шахту.
    shaft = False
    if len(faces) == 2:
        (ax, ay, first), (bx, by, second) = faces
        sides = {first, second}
        shaft = ax * bx + ay * by < -0.99 and "room" in sides and (manual_shaft or "shaft" in sides)
    return with_zone, without_zone, wet_face, shaft


def _short_wet_wall(item: WallsConstruction, zones: Sequence[PartitionZone]) -> bool:
    """Короткий прямой простенок: торцы отличаем по сечению, не по порогу длинных граней."""
    shell = item.polygon.shell
    if len(shell) != 4 or item.polygon.holes or item.thickness_status != "matched":
        return False
    # Единая начальная вершина и направление: после округления противоположные
    # стороны могут отличаться на десятую мм. И пробы не должны зависеть от обхода.
    index = min(range(4), key=shell.__getitem__)
    a, b, c, d = shell[index:] + shell[:index]
    if math.dist(a, b) < math.dist(a, d):
        b, d = d, b
    length, depth = item.length_axis_mm, item.thickness_measured_mm
    if not 0 < depth < length < SIDE_MIN_EDGE_MM:
        return False
    # В walls.json координаты и размеры округлены до десятых мм. Проверяем
    # обе стороны и диагонали, а не только габарит (косой торец, ниша).
    diagonal = math.hypot(length, depth)
    if any(
        not math.isclose(actual, expected, abs_tol=0.1)
        for actual, expected in (
            (math.dist(a, d), depth),
            (math.dist(a, b), length),
            (math.dist(b, c), depth),
            (math.dist(c, d), length),
            (math.dist(a, c), diagonal),
            (math.dist(b, d), diagonal),
        )
    ):
        return False
    # На каждой стороне все пробы в одном помещении, на противоположных
    # сторонах — разные помещения. Перекрытие зон или пустота не дают высоту.
    owners: set[int] = set()
    for start, end, opposite in ((a, b, d), (d, c, a)):
        normal_length = math.dist(start, opposite)
        if not normal_length:
            return False
        side: set[int] = set()
        for t in SIDE_PROBE_FRACTIONS:
            x, y = (
                start[i]
                + (end[i] - start[i]) * t
                + (start[i] - opposite[i]) * PARTITION_ZONE_REACH_MM / normal_length
                for i in (0, 1)
            )
            hits = [i for i, zone in enumerate(zones) if _in_ring((x, y), zone.shell)]
            if len(hits) != 1:
                return False
            side.add(hits[0])
        if len(side) != 1:
            return False
        owners.update(side)
    return len(owners) == 2 and any(zones[i].room_type in WET_ROOM_TYPES for i in owners)


def classify_partition(
    construction: WallsConstruction,
    props: CadConstructionProps,
    zones: Sequence[PartitionZone],
    *,
    enable_ar_classification: bool = False,
) -> CadHeightBasis | None:
    """Основание высоты кладочной перегородки. Явное назначение стены имеет приоритет.

    - `bathroom_wall` - грань вдоль санузла или ванной: полная высота стены листа;
    - `shaft_enclosure` - в режиме АР напротив квартиры или МОП явно задана шахта;
    - `partition_unresolved` - неполное покрытие сторон, в режиме АР также 100 < t ≤ 150 мм;
    - `apartment_partition` - между комнатами одной квартиры с известным номером: маячный ряд.
    """
    if construction.kind != "masonry":
        return None
    nominal = construction.thickness_nominal_mm
    if nominal is None or (enable_ar_classification and not 0 < nominal <= PARTITION_REVIEW_MAX_MM):
        return None
    manual_shaft = enable_ar_classification and props.purpose == "shaft"
    if props.purpose in _NOT_PARTITION_PURPOSES and not manual_shaft:
        return None
    if nominal > PARTITION_MAX_THICKNESS_MM:
        return "partition_unresolved" if enable_ar_classification else None
    touched = _touched_zones(construction.polygon.shell, zones)
    if not touched:
        return None
    apartment = all(zone.kind == APARTMENT_ROOM_KIND for zone in touched)
    numbers = {(zone.apartment_no or "").strip() for zone in touched}
    same_apartment = apartment and len(numbers) == 1 and "" not in numbers
    if not enable_ar_classification and not same_apartment:
        return None
    check_shaft = enable_ar_classification and (
        manual_shaft or any(_is_shaft_zone(zone) for zone in touched)
    )
    with_zone, without_zone, wet_face, shaft = _wall_side_coverage(
        construction.polygon.shell,
        touched,
        check_shaft=check_shaft,
        manual_shaft=manual_shaft,
    )
    if check_shaft:
        if shaft and 0 < construction.thickness_measured_mm <= PARTITION_MAX_THICKNESS_MM:
            return "shaft_enclosure"
        return "partition_unresolved"
    incomplete = without_zone >= UNRESOLVED_SIDE_SHARE * (with_zone + without_zone)
    if enable_ar_classification and with_zone > 0 and incomplete:
        return "partition_unresolved"
    if not same_apartment:
        return None
    if wet_face:
        return "bathroom_wall"
    if any(zone.room_type in WET_ROOM_TYPES for zone in touched):
        if not (with_zone or without_zone) and _short_wet_wall(construction, touched):
            return "bathroom_wall"
        return "partition_unresolved"
    if without_zone > 0 and with_zone == 0:
        return None  # все грани без зон: не квартирная стена
    if incomplete:
        return "partition_unresolved"
    return "apartment_partition"


def is_apartment_partition(
    construction: WallsConstruction,
    props: CadConstructionProps,
    zones: Sequence[PartitionZone],
) -> bool:
    """Перегородка с маячным рядом: `classify_partition` даёт `apartment_partition`."""
    return classify_partition(construction, props, zones) == "apartment_partition"


def classify_partitions(
    items: Sequence[WallsConstruction],
    props_by_key: PropsByKey,
    zones: Sequence[PartitionZone],
    *,
    enable_ar_classification: bool = False,
) -> dict[str, CadHeightBasis]:
    """Класс перегородок листа по адресам (по геометрии и зонам, без учёта ответа)."""
    if not zones and not enable_ar_classification:
        return {}
    result: dict[str, CadHeightBasis] = {}
    defaults = CadConstructionProps()
    for item in items:
        basis = classify_partition(
            item,
            props_by_key.get(item.id, (defaults, False))[0],
            zones,
            enable_ar_classification=enable_ar_classification,
        )
        if basis is not None:
            result[item.id] = basis
    return result


def partition_heights_by_id(
    classes: Mapping[str, CadHeightBasis], partition: PartitionContext | None
) -> dict[str, PartitionHeight | PartitionRule]:
    """Сохраняем класс даже без ответа, иначе у перегородки появится высота этажа."""
    result: dict[str, PartitionHeight | PartitionRule] = {}
    for key, basis in classes.items():
        if (
            basis == "apartment_partition"
            and partition is not None
            and partition.height is not None
        ):
            result[key] = partition.height
        else:
            result[key] = PartitionRule(basis)
    return result


def _jamb_openings(
    document: WallsDocument,
    keys: Collection[str],
    props_by_key: PropsByKey,
) -> frozenset[str]:
    """Проверяем оба откоса, даже если хозяином выбрана полноразмерная стена."""
    active = {
        key
        for key in keys
        if key not in props_by_key or props_by_key[key][0].height_override_mm is None
    }
    if not active:
        return frozenset()
    return frozenset(
        o.id
        for o in document.openings
        if not (o.kind == "door" and o.status == "no_data")
        and (o.host_id in active or not active.isdisjoint(o.adjacent_ids))
    )


def marker_row_gap_ids(
    document: WallsDocument,
    partition_heights: Mapping[str, PartitionHeight | PartitionRule],
    props_by_key: PropsByKey,
) -> frozenset[str]:
    """Проёмы маячного ряда: проём, у которого хотя бы один откос - маячный ряд.

    Откос - хозяин или примыкающая конструкция с действующим маячным рядом (ответ принят, ручной
    высоты нет). По проекту такая стена - один блок высотой ряда: перемычка над проёмом
    бесполезна, поэтому в проёме нет ни полотна, ни перемычки, ни надпроёмной части, из кладки он
    не вычитается. Относится к двери, разрыву и окну, в том числе к проёму между рядом и стеной на
    полную высоту. Перемычка остаётся, когда оба откоса - стены на полную высоту или проём в оси
    такой стены (дверь в стене санузла). Дверь без разрыва в контуре (`no_data`) сюда не входит.
    Чистая функция.
    """
    keys = {k for k, h in partition_heights.items() if isinstance(h, PartitionHeight)}
    return _jamb_openings(document, keys, props_by_key)


def pending_partition_openings(
    document: WallsDocument,
    partition_heights: Mapping[str, PartitionHeight | PartitionRule],
    props_by_key: PropsByKey,
) -> frozenset[str]:
    """Неизвестные по классификации откосы, в том числе у окон общего вида."""
    keys = {k for k, h in partition_heights.items() if isinstance(h, PartitionRule) and h.pending}
    return _jamb_openings(document, keys, props_by_key)


@dataclass(frozen=True, slots=True)
class OpeningReview:
    pending: frozenset[str]
    marker_gaps: frozenset[str]
    warnings: list[tuple[str, str]]


def review_openings(
    document: WallsDocument,
    partition_heights: Mapping[str, PartitionHeight | PartitionRule],
    props_by_key: PropsByKey,
    levels: EffectiveLevels,
) -> OpeningReview:
    """Общая проверка откосов для расчёта и детали, до выбора высоты самого проёма."""
    pending = set(pending_partition_openings(document, partition_heights, props_by_key))
    markers = marker_row_gap_ids(document, partition_heights, props_by_key)
    defaults = CadConstructionProps()
    heights = {
        item.id: construction_height(
            props_by_key.get(item.id, (defaults, False))[0], levels, partition_heights.get(item.id)
        ).height_mm
        for item in (*document.constructions, *document.frame_partitions)
    }
    issues: dict[str, list[str]] = defaultdict(list)
    for o in document.openings:
        if o.id in pending:
            continue  # причина уже указана в partition_warnings для этого участка
        if o.kind == "window" or (o.kind == "door" and o.status == "no_data"):
            continue
        tops = {heights.get(k) for k in (*o.adjacent_ids, o.host_id) if k is not None}
        if None in tops:
            issues["jamb_height_missing"].append(o.id)
        elif o.id in markers:
            continue  # доказанный разрыв выкладки не нуждается в перемычке
        elif len(tops) > 1:
            issues["jamb_height_conflict"].append(o.id)
        elif levels.opening_floor_conflict:
            issues["opening_floor_conflict"].append(o.id)
        else:
            continue
        pending.add(o.id)
    reasons = {
        "jamb_height_missing": "Не определён верх откоса",
        "jamb_height_conflict": "Разные верхи откосов",
        "opening_floor_conflict": "Чистый пол противоречит отметке плиты или пирогу пола",
    }
    warnings = [
        (code, f"{reasons[code]}. Проёмы отложены ({len(ids)}): {', '.join(ids[:10])}.")
        for code, ids in issues.items()
    ]
    return OpeningReview(frozenset(pending), markers - pending, warnings)


# Классы перегородок, у которых дверь - внутриквартирная (маячный ряд, санузел, обстройка шахты).
_INTERIOR_DOOR_BASES: Final = frozenset({"apartment_partition", "bathroom_wall", "shaft_enclosure"})
BALCONY_ROOM_TYPE: Final = "balcony"


def interior_apartment_door_ids(
    document: WallsDocument,
    classes: Mapping[str, CadHeightBasis],
    zones: Sequence[PartitionZone],
) -> frozenset[str]:
    """Внутриквартирные двери: адреса проёмов `door` (любой статус), которых нет при «без отделки».

    Дверь внутриквартирная, если хозяин или хотя бы один откос (`adjacent_ids`) - перегородка
    квартиры (класс из `classify_partitions`), а контур проёма (контур перемычки, иначе контур
    хозяина) с допуском `PARTITION_ZONE_REACH_MM` не касается зон МОП, балкона и зон другой
    квартиры (не той, которой принадлежит перегородка). Входная дверь, дверь между квартирами и
    балконная в неё не входят. Без зон - пусто. Чистая функция.
    """
    if not zones or not classes:
        return frozenset()
    shells = {c.id: c.polygon.shell for c in document.constructions}
    result: set[str] = set()
    for opening in document.openings:
        if opening.kind != "door":
            continue
        jambs = list(opening.adjacent_ids)
        if opening.host_id is not None:
            jambs.append(opening.host_id)
        partitions = [key for key in jambs if classes.get(key) in _INTERIOR_DOOR_BASES]
        if not partitions:
            continue
        ring = opening.lintel
        if ring is None and opening.host_id is not None:
            ring = shells.get(opening.host_id)
        if ring is None:
            continue
        own = {
            (zone.apartment_no or "").strip()
            for key in partitions
            for zone in _touched_zones(shells.get(key, []), zones)
        }
        if len(own) != 1 or "" in own:
            continue  # перегородка не принадлежит одной квартире: не внутриквартирная
        touched = _touched_zones(ring, zones)
        if any(
            zone.kind != APARTMENT_ROOM_KIND
            or zone.room_type == BALCONY_ROOM_TYPE
            or (zone.apartment_no or "").strip() not in own
            for zone in touched
        ):
            continue
        result.add(opening.id)
    return frozenset(result)


def without_finish(partition: PartitionContext | None) -> bool:
    """Принят ответ «Отделка квартир: без отделки (Shell&Core)»."""
    return (
        partition is not None
        and partition.finishing is not None
        and partition.finishing.without_finish
    )


def finish_excluded_doors(
    document: WallsDocument,
    classes: Mapping[str, CadHeightBasis],
    partition: PartitionContext | None,
    skipped: frozenset[str],
) -> frozenset[str]:
    """Считаем только те двери, которые без ответа «без отделки» попали бы в итог."""
    if partition is None or not without_finish(partition):
        return frozenset()
    interior = interior_apartment_door_ids(document, classes, partition.zones)
    return frozenset(
        o.id
        for o in document.openings
        if o.id in interior and o.id not in skipped and o.status != "no_data"
    )


def without_finish_warning(excluded_doors: int) -> tuple[str, str]:
    return (
        WARNING_APARTMENT_WITHOUT_FINISH,
        "Квартиры без отделки (ответ к документации): внутриквартирные двери не учитываются - "
        f"{excluded_doors} шт., отделка квартир не считается.",
    )


def partition_warnings(
    partition: PartitionContext | None,
    heights: Mapping[str, PartitionHeight | PartitionRule],
    props_by_key: PropsByKey,
) -> list[tuple[str, str]]:
    """Различаем нехватку зон и отсутствие ответа для уже распознанного маячного ряда."""
    if partition is None:
        return []
    if partition.height is not None and not any(
        zone.kind == APARTMENT_ROOM_KIND for zone in partition.zones
    ):
        return [(WARNING_APARTMENT_ZONES_MISSING, MESSAGE_APARTMENT_ZONES_MISSING)]
    pending = {
        rule.basis
        for key, rule in heights.items()
        if isinstance(rule, PartitionRule)
        and rule.pending
        and (key not in props_by_key or props_by_key[key][0].height_override_mm is None)
    }
    warnings = []
    if "partition_unresolved" in pending:
        warnings.append((WARNING_PARTITION_UNRESOLVED, MESSAGE_PARTITION_UNRESOLVED))
    if "apartment_partition" in pending:
        warnings.append((WARNING_PARTITION_HEIGHT_UNKNOWN, MESSAGE_PARTITION_HEIGHT_UNKNOWN))
    return warnings


@dataclass(frozen=True, slots=True)
class Computed:
    """Величины конструкции без округления (для итогов) и их представление для ответа."""

    thickness_mm: float | None
    height_mm: int | None
    length_m: float | None
    wall_area_m2: float | None
    volume_m3: float | None
    status: CadComputedStatus
    sources: CadComputedSourcesRead
    warnings: list[CadConstructionWarning] = field(default_factory=list)
    # Площадь плиты нетто, м2; у стен `None`.
    area_m2: float | None = None
    height_basis: CadHeightBasis | None = None
    # Толщина группы, если она не равна `thickness_mm` (`measured_group_mm`).
    measured_group_mm: float | None = None

    @property
    def group_thickness_mm(self) -> float | None:
        """Толщина в ключе группы итогов и ВОР; в расчёт величин не идёт."""
        return self.thickness_mm if self.measured_group_mm is None else self.measured_group_mm

    def read(self) -> CadConstructionComputedRead:
        return CadConstructionComputedRead(
            thickness_mm=self.thickness_mm,
            height_mm=self.height_mm,
            length_m=_round(self.length_m, 3),
            wall_area_m2=_round(self.wall_area_m2, 3),
            volume_m3=_round(self.volume_m3, 4),
            status=self.status,
            sources=self.sources,
            warnings=self.warnings,
            area_m2=_round(self.area_m2, 3),
            height_basis=self.height_basis,
            group_thickness_mm=self.group_thickness_mm,
        )


def _round(value: float | None, digits: int) -> float | None:
    return None if value is None else round(value, digits)


WINDOW_HEIGHT_UNKNOWN: Final = "window_height_unknown"
WINDOW_HEIGHT_UNKNOWN_MESSAGE: Final = "Высота окна неизвестна: окна не вычтены из кладки"


# Окна с принятой высотой по виду фасада (ADR-0048): id проёма -> подоконник и верх окна, мм от
# чистого пола. Только окна без `opening_height_mm`; непринятые виды сюда не попадают.
WindowSpans = Mapping[str, FacadeWindowHeight]
FACADE_WINDOWS_CANDIDATE: Final = "facade_windows_candidate"


def has_opening_height(opening: WallsOpening, spans: WindowSpans | None = None) -> bool:
    """Разрыв или окно с высотой проёма из walls.json или принятого вида фасада (дверь — нет)."""
    if opening.kind == "gap":
        return (
            opening.opening_height_mm is not None
            and opening.opening_height_mm > 0
            and opening.opening_height_status
            in (None, "observed", "manual", "operator", "derived", "assumption", "assumed")
        )
    if opening.kind != "window":
        return False
    return opening.opening_height_mm is not None or (
        spans is not None and opening.kind == "window" and opening.id in spans
    )


def windows_without_height(
    openings: Sequence[WallsOpening], spans: WindowSpans | None = None
) -> int:
    """Окна без высоты: в объём не входят, надоконная часть не строится."""
    return sum(
        1
        for o in openings
        if o.kind == "window"
        and o.opening_height_mm is None
        and (spans is None or o.id not in spans)
    )


def _void_height_mm(
    opening: WallsOpening, wall_height_mm: float, spans: WindowSpans | None
) -> float:
    """Высота пустоты проёма в стене высотой `wall_height_mm`.

    Окно с высотой фасада - от подоконника до верха окна, обрезанная по высоте стены: подоконник
    выше верха стены даёт нулевую пустоту.
    """
    span = None if spans is None or opening.kind != "window" else spans.get(opening.id)
    if span is not None and opening.opening_height_mm is None:
        return max(
            0.0,
            min(float(span.head_mm), wall_height_mm) - min(float(span.sill_mm), wall_height_mm),
        )
    return float(opening.opening_height_mm or 0)


def is_detached_window(opening: WallsOpening, host: WallsConstruction) -> bool:
    """Окно у монолитного хозяина, чей пролёт хозяин не занимает: стены-монолита под окном нет.

    Колонна и пилон кончаются гранью у проёма; у монолитной стены пролёта нет при `no_data`. Окно,
    вырезанное в монолитной стене, остаётся её частью.
    """
    return opening.kind == "window" and (
        host.kind in ("monolith_column", "monolith_pylon")
        or (host.kind == "monolith_wall" and opening.status == "no_data")
    )


def _gap_above_mm(
    opening: WallsOpening, wall_height_mm: int, spans: WindowSpans | None, levels: EffectiveLevels
) -> float:
    """Кладка вне пустоты проёма: высота стены минус высота пустоты (окно - минус `head - sill`).

    Для разрыва и окна с высотой по плану пустота от пола; для окна с высотой фасада она между
    подоконником и верхом окна, кладка под подоконником и над окном остаётся.
    """
    if opening.kind == "gap" and opening.opening_height_mm is not None:
        return levels.above_opening_mm(wall_height_mm, opening.opening_height_mm)
    return max(0.0, float(wall_height_mm) - _void_height_mm(opening, float(wall_height_mm), spans))


# Надёжность происхождения: у разрывов с разным статусом в ответ идёт наименее надёжный.
_SOURCE_RANK: Final[tuple[CadValueSource, ...]] = ("assumption", "derived", "observed", "manual")


def _gap_height_source(
    gaps: Sequence[WallsOpening], spans: WindowSpans | None = None
) -> CadValueSource:
    sources: list[CadValueSource] = []
    for o in gaps:
        if o.opening_height_mm is None and spans is not None and o.id in spans:
            # высота принятого вида фасада - `observed`; ручной ввод листа - `manual`
            sources.append("manual" if spans[o.id].source == "manual" else "observed")
        else:
            sources.append(source_of(o.opening_height_status or "assumption") or "assumption")
    return min(sources, key=_SOURCE_RANK.index)


def has_measured_section(construction: WallsConstruction) -> bool:
    """Монолит без номинала, у которого cad_walls v1.17 отдал габарит сечения `section_mm`."""
    return (
        construction.thickness_nominal_mm is None
        and construction.section_mm is not None
        and _is_monolith_kind(construction.kind)
        and construction.thickness_measured_mm > 0
    )


def measured_group_mm(thickness_mm: float) -> float:
    """Группа монолита без номинала: измеренная толщина, округлённая до 10 мм.

    Одна колонна 550 на разных листах измеряется как 547...554: точный ключ дробил её на группы.
    """
    steps = math.floor(thickness_mm / MEASURED_GROUP_STEP_MM + 0.5)
    return float(max(steps, 1) * MEASURED_GROUP_STEP_MM)


def compute_construction(
    construction: WallsConstruction,
    host_openings: list[WallsOpening],
    props: CadConstructionProps,
    levels: EffectiveLevels,
    material: CadConstructionMaterialRead | None = None,
    partition_height: PartitionHeight | PartitionRule | None = None,
    window_spans: WindowSpans | None = None,
) -> Computed:
    """Величины одной конструкции; `host_openings` — проёмы, чья несущая стена — она.

    `material` — действующий материал (по умолчанию из `effective_material`).
    `window_spans` — окна с принятой высотой по виду фасада: кладка под подоконником и над окном
    остаётся, вычитается пустота `head - sill`.
    `partition_height` — высота маячного ряда, если это внутриквартирная перегородка и ответ
    принят, либо полная высота с причиной (стена санузла, обстройка шахты); приоритет: ввод
    человека, маячный ряд, высота стены листа.
    """
    if material is None:
        material = effective_material(construction, props)
    thickness: float | None
    thickness_source: CadValueSource | None
    group_mm: float | None = None
    if props.thickness_override_mm is not None:
        thickness, thickness_source = float(props.thickness_override_mm), "manual"
    elif construction.thickness_nominal_mm is not None:
        thickness, thickness_source = construction.thickness_nominal_mm, "derived"
    elif has_measured_section(construction):
        # cad_walls v1.17: монолит без номинала с габаритом сечения — толщина измеренная,
        # длина оси × толщина = площадь в плане, объём = площадь × высота. Группа итогов и ВОР —
        # с шагом 10 мм: измеренная толщина от листа к листу плавает.
        thickness, thickness_source = float(round(construction.thickness_measured_mm)), "derived"
        group_mm = measured_group_mm(construction.thickness_measured_mm)
    else:
        thickness, thickness_source = None, None

    chosen = construction_height(props, levels, partition_height)
    height, height_source = chosen.height_mm, chosen.source

    # Дверь без разрыва (`no_data`): полигон стены сплошной, надпроёмной части нет вовсе.
    doors = (
        [o for o in host_openings if o.kind == "door" and o.status != "no_data"]
        if props.count_openings
        else []
    )
    # В объём хозяина не идут монолитные перемычки в кладке и перегородках: у них своя группа.
    host_is_monolith = _is_monolith_kind(construction.kind)
    volume_doors = [o for o in doors if host_is_monolith or not is_monolith_lintel(o)]
    # Разрыв или окно с заданной высотой (v1.9, v1.12): надпроёмная часть считается как у двери;
    # без высоты — нет.
    gaps = (
        [
            o
            for o in host_openings
            if has_opening_height(o, window_spans) and not is_detached_window(o, construction)
        ]
        if props.count_openings
        else []
    )
    volume_gaps = [o for o in gaps if host_is_monolith or not is_monolith_lintel(o)]
    warnings: list[CadConstructionWarning] = []
    if thickness is None:
        warnings.append("thickness_check")
    door_height_missing = any(door_height_mm(o, levels) is None for o in doors)
    if height is None or door_height_missing:
        warnings.append("height_missing")
    if any(
        not has_opening_height(o, window_spans) if o.kind != "door" else o.status == "no_data"
        for o in host_openings
    ):
        warnings.append("opening_no_data")
    if any(o.kind == "door" and o.status == "estimate" for o in host_openings):
        warnings.append("opening_estimate")
    if material.value is None and material.hint_status in ("not_in_legend", "conflict"):
        warnings.append("material_check")

    status: CadComputedStatus = "ok"
    if thickness is None:
        status = "thickness_check"
    elif height is None or door_height_missing:
        status = "height_missing"

    length_m: float | None = None
    wall_area_m2: float | None = None
    volume_m3: float | None = None
    if thickness is not None:
        # Длина — по оси из скрипта (площадь / измеренная толщина), объём — по номиналу:
        # штриховка бывает шире номинала (отделка, линии), площадь в плане завышает объём.
        length_mm = construction.length_axis_mm
        base_mm3_per_h = length_mm * thickness
        length_m = length_mm / 1000
        if height is not None and not door_height_missing:

            def above_door(o: WallsOpening) -> int:
                own = door_height_mm(o, levels)
                return 0 if own is None else levels.above_opening_mm(height, own)

            volume_above = math.fsum(o.width_mm * thickness * above_door(o) for o in volume_doors)
            area_above = math.fsum(o.width_mm * above_door(o) for o in doors)
            volume_above += math.fsum(
                o.width_mm * thickness * _gap_above_mm(o, height, window_spans, levels)
                for o in volume_gaps
            )
            if window_spans:
                # окно с монолитной перемычкой: над окном кладку заменяет перемычка (своя группа),
                # а кладка под подоконником остаётся в объёме хозяина
                volume_above += math.fsum(
                    o.width_mm * thickness * min(float(window_spans[o.id].sill_mm), float(height))
                    for o in gaps
                    if o not in volume_gaps and o.id in window_spans and o.opening_height_mm is None
                )
            area_above += math.fsum(
                o.width_mm * _gap_above_mm(o, height, window_spans, levels) for o in gaps
            )
            if construction.kind != "frame_partition":
                volume_m3 = (base_mm3_per_h * height + volume_above) / _MM3_IN_M3
            wall_area_m2 = length_m * height / 1000 + area_above / _MM2_IN_M2
    return Computed(
        thickness_mm=thickness,
        height_mm=height,
        length_m=length_m,
        wall_area_m2=wall_area_m2,
        volume_m3=volume_m3,
        status=status,
        sources=CadComputedSourcesRead(
            thickness=thickness_source,
            height=height_source,
            door_height=_door_height_source(doors, levels),
            gap_opening_height=_gap_height_source(gaps, window_spans) if gaps else None,
        ),
        warnings=warnings,
        height_basis=chosen.basis,
        measured_group_mm=group_mm,
    )


@dataclass(frozen=True, slots=True)
class SheetResult:
    heights: CadHeightsRead
    constructions: list[CadConstructionRead]
    openings: list[CadOpeningRead]
    # Объекты для сводки и сверки. В openings остаются и проёмы без полотна.
    counted_doors: tuple[CadOpeningRead, ...]
    totals: list[CadConstructionGroupRead]
    summary: CadConstructionsSummaryRead
    # Предупреждения листа (маячный ряд перегородок, окна без высоты): `(код, текст)`.
    partition_warnings: list[tuple[str, str]] = field(default_factory=list)


PropsByKey = Mapping[str, tuple[CadConstructionProps, bool]]

# Адрес плиты листа в параметрах конструкций (у файла без `id` у плиты — он же). У листа из
# нескольких частей плиты это адрес основной (самой большой) части; прочие — `slab-N`.
SLAB_ID: Final = "slab"


def slab_main_index(slab: WallsSlab) -> int:
    """Индекс основной части плиты в `parts` (контур совпадает с `slab.shell`); нет - первая."""
    return next((i for i, part in enumerate(slab.parts) if part.shell == slab.shell), 0)


def slab_ids(slab: WallsSlab | None) -> list[str]:
    """Адреса конструкций плиты листа: основная часть — `slab`, остальные — `slab-{i+1}`.

    Номер - позиция части в `parts` плюс один (`slab-2`, `slab-3`...). Нет плиты - пусто; плита без
    `parts` (старый файл) или из одной части - один адрес `slab`.
    """
    if slab is None:
        return []
    if len(slab.parts) <= 1:
        return [SLAB_ID]
    main = slab_main_index(slab)
    return [SLAB_ID if i == main else f"{SLAB_ID}-{i + 1}" for i in range(len(slab.parts))]


@dataclass(frozen=True, slots=True)
class SlabInput:
    """Плита перекрытия листа: контур, площадь и только ВКЛЮЧЁННЫЕ отверстия (shell, area_mm2)."""

    id: str
    shell: list[list[float]]
    area_mm2: float
    holes: list[tuple[list[list[float]], float]] = field(default_factory=list)
    # Доля плиты, идущая в объёмы: остальное посчитано на планах частей этажа (ADR-0065).
    share: float = 1.0

    @property
    def net_area_mm2(self) -> float:
        """Площадь нетто: контур минус включённые отверстия, не меньше нуля; от неё - доля."""
        return max(0.0, self.area_mm2 - math.fsum(area for _shell, area in self.holes)) * self.share


def _ring_centroid(shell: list[list[float]]) -> list[float]:
    """Центроид многоугольника по формуле площади; у вырожденного кольца — среднее вершин."""
    n = len(shell)
    twice_area = 0.0
    cx = 0.0
    cy = 0.0
    for i in range(n):
        x0, y0 = shell[i][0], shell[i][1]
        x1, y1 = shell[(i + 1) % n][0], shell[(i + 1) % n][1]
        cross = x0 * y1 - x1 * y0
        twice_area += cross
        cx += (x0 + x1) * cross
        cy += (y0 + y1) * cross
    if abs(twice_area) < 1e-9:
        return [
            math.fsum(p[0] for p in shell) / max(n, 1),
            math.fsum(p[1] for p in shell) / max(n, 1),
        ]
    return [cx / (3.0 * twice_area), cy / (3.0 * twice_area)]


def _bbox(shell: list[list[float]]) -> list[float]:
    xs = [p[0] for p in shell]
    ys = [p[1] for p in shell]
    return [min(xs), min(ys), max(xs), max(ys)] if xs else [0.0, 0.0, 0.0, 0.0]


def _slab_material(props: CadConstructionProps) -> CadConstructionMaterialRead:
    """Материал плиты: только ввод человека; подсказки из условных обозначений у плиты нет."""
    if props.material is not None:
        return CadConstructionMaterialRead(
            value=props.material, source="manual", hint_status=None, evidence=[]
        )
    return CadConstructionMaterialRead(value=None, source=None, hint_status=None, evidence=[])


def compute_slab(slab: SlabInput, props: CadConstructionProps, levels: EffectiveLevels) -> Computed:
    """Величины плиты: площадь нетто и объём = нетто x толщина (мм -> м2, м3)."""
    thickness: float | None
    source: CadValueSource | None
    if props.thickness_override_mm is not None:
        thickness, source = float(props.thickness_override_mm), "manual"
    elif levels.slab_thickness.value_mm is not None:
        thickness, source = float(levels.slab_thickness.value_mm), levels.slab_thickness.source
    else:
        thickness, source = None, None
    net_mm2 = slab.net_area_mm2
    return Computed(
        thickness_mm=thickness,
        height_mm=None,
        length_m=None,
        wall_area_m2=None,
        volume_m3=None if thickness is None else net_mm2 * thickness / _MM3_IN_M3,
        status="ok" if thickness is not None else "thickness_check",
        sources=CadComputedSourcesRead(thickness=source, height=None, door_height=None),
        warnings=[] if thickness is not None else ["thickness_check"],
        area_m2=net_mm2 / _MM2_IN_M2,
    )


def slab_read(
    slab: SlabInput,
    computed: Computed,
    props: CadConstructionProps,
    material: CadConstructionMaterialRead,
    accepted: bool,
) -> CadConstructionRead:
    thickness = computed.thickness_mm
    return CadConstructionRead(
        id=slab.id,
        kind="floor_slab",
        source_layers=[],
        polygon=WallsPolygon(shell=slab.shell, holes=[shell for shell, _area in slab.holes]),
        centroid=_ring_centroid(slab.shell),
        bbox=_bbox(slab.shell),
        area_plan_m2=round(slab.net_area_mm2 / _MM2_IN_M2, 4),
        thickness_measured_mm=thickness if thickness is not None else 0.0,
        thickness_nominal_mm=thickness,
        thickness_status="matched" if thickness is not None else "check",
        computed=computed.read(),
        props=props,
        material=material,
        accepted=accepted,
    )


@dataclass(frozen=True, slots=True)
class LintelGroup:
    """Монолитные перемычки одной толщины хозяина: ширины проёмов и объёмы, мм и м3."""

    widths_mm: list[float] = field(default_factory=list)
    volumes_m3: list[float] = field(default_factory=list)


def compute_lintels(
    document: WallsDocument,
    items: list[WallsConstruction],
    props_by_key: PropsByKey,
    levels: EffectiveLevels,
    partition_heights: Mapping[str, PartitionHeight | PartitionRule] | None = None,
    window_spans: WindowSpans | None = None,
    review: OpeningReview | None = None,
) -> tuple[dict[float, LintelGroup], int]:
    """Монолитные перемычки над проёмами стен не из монолита: группы по толщине хозяина.

    Объём = площадь контура в плане x (высота хозяина - высота двери). Высота хозяина - как у
    `construction_height` (у внутриквартирной перегородки - маячный ряд). Возвращает группы и
    число перемычек без определимого объёма (нет хозяина, толщины или высоты). Над окном с принятой
    высотой по фасаду перемычка - от верха окна (`head`) до верха стены.
    """
    hosts = {c.id: c for c in items}
    if review is None:
        review = review_openings(document, partition_heights or {}, props_by_key, levels)
    groups: dict[float, LintelGroup] = defaultdict(LintelGroup)
    without_volume = 0
    for opening in document.openings:
        if opening.id in review.marker_gaps or (
            opening.kind == "door" and opening.status == "no_data"
        ):
            continue
        span = (
            window_spans.get(opening.id)
            if window_spans is not None and opening.kind == "window"
            else None
        )
        if opening.kind == "window" and opening.opening_height_mm is None and span is None:
            continue  # окно без высоты: перемычка не строится, допущения о высоте нет
        if not is_monolith_lintel(opening) or opening.lintel is None:
            continue
        host = hosts.get(opening.host_id) if opening.host_id is not None else None
        detached = host is not None and is_detached_window(opening, host)
        if host is not None and _is_monolith_kind(host.kind) and not detached:
            continue  # перемычка уже в объёме монолитного хозяина
        if host is None:
            without_volume += 1
            continue
        props = props_by_key.get(host.id, (CadConstructionProps(), False))[0]
        if not props.count_openings:
            continue
        if (
            opening.id in review.pending
            or (opening.kind == "gap" and not has_opening_height(opening))
            or (opening.kind != "window" and levels.opening_floor_conflict)
        ):
            without_volume += 1
            continue
        thickness = (
            float(props.thickness_override_mm)
            if props.thickness_override_mm is not None
            else host.thickness_nominal_mm
        )
        if detached and opening.thickness_mm is not None:
            # толщина колонны к перемычке отношения не имеет: берётся толщина самого проёма
            thickness = measured_group_mm(opening.thickness_mm)
        height = construction_height(
            props, levels, None if partition_heights is None else partition_heights.get(host.id)
        ).height_mm
        opening_height = (
            door_height_mm(opening, levels) if opening.kind == "door" else opening.opening_height_mm
        )
        if opening_height is None and span is not None:
            opening_height = span.head_mm
        if thickness is None or height is None or opening_height is None:
            without_volume += 1
            continue
        above = (
            float(height) - float(opening_height)
            if opening.kind == "window"
            else levels.above_opening_mm(height, opening_height)
        )
        if above <= 0:
            continue
        group = groups[thickness]
        group.widths_mm.append(opening.width_mm)
        group.volumes_m3.append(_ring_area_mm2(opening.lintel) * above / _MM3_IN_M3)
    return groups, without_volume


@dataclass(slots=True)
class WindowInfill:
    """Заполнение у окон в пролёте между колоннами: материал и толщина по плану неизвестны."""

    count: int = 0
    length_mm: float = 0.0
    area_mm2: float = 0.0


def compute_window_infill(
    openings: Sequence[WallsOpening],
    items: Sequence[WallsConstruction],
    props_by_key: PropsByKey,
    levels: EffectiveLevels,
    partition_heights: Mapping[str, PartitionHeight | PartitionRule] | None = None,
    window_spans: WindowSpans | None = None,
) -> WindowInfill:
    """Часть стены под окном (и над ним, если перемычка не монолитная) у колонн и пилонов.

    Ни в бетон, ни в кладку не входит: отдельная строка сводки, пока человек не задал материал.
    Окно без высоты не считается - оно уже в `unaccounted_gap_openings`.
    """
    hosts = {c.id: c for c in items}
    result = WindowInfill()
    for opening in openings:
        host = hosts.get(opening.host_id) if opening.host_id is not None else None
        if (
            host is None
            or not is_detached_window(opening, host)
            or not has_opening_height(opening, window_spans)
        ):
            continue
        props = props_by_key.get(host.id, (CadConstructionProps(), False))[0]
        height = construction_height(
            props, levels, None if partition_heights is None else partition_heights.get(host.id)
        ).height_mm
        if height is None or not props.count_openings:
            continue
        span = None if window_spans is None else window_spans.get(opening.id)
        if is_monolith_lintel(opening):
            from_plan = span is None or opening.opening_height_mm is not None
            infill = 0.0 if from_plan or span is None else min(float(span.sill_mm), float(height))
        else:
            infill = _gap_above_mm(opening, height, window_spans, levels)
        if infill <= 0:
            continue
        result.count += 1
        result.length_mm += opening.width_mm
        result.area_mm2 += opening.width_mm * infill
    return result


def masonry_above_door_host(
    opening: WallsOpening, hosts: Mapping[str, WallsConstruction]
) -> str | None:
    """Конструкция, в которую входит часть стены над проёмом; хозяина нет - `None`.

    Кладка над дверью у монолитного хозяина относится к соседней кладке из `adjacent_ids`, а не к
    бетону; соседней кладки нет - остаётся у хозяина.
    """
    if opening.host_id is None or opening.host_id not in hosts:
        return None
    if (
        opening.kind == "door"
        and opening.lintel_material == "masonry"
        and _is_monolith_kind(hosts[opening.host_id].kind)
    ):
        for key in opening.adjacent_ids:
            if key in hosts and hosts[key].kind == "masonry":
                return key
    return opening.host_id


def without_items(document: WallsDocument, excluded: Collection[str]) -> WallsDocument:
    """Лист без конструкций и проёмов с этими адресами (посчитаны на других листах)."""
    return document.model_copy(
        update={
            "constructions": [c for c in document.constructions if c.id not in excluded],
            "frame_partitions": [c for c in document.frame_partitions if c.id not in excluded],
            "openings": [o for o in document.openings if o.id not in excluded],
        }
    )


def compute_sheet(
    document: WallsDocument,
    props_by_key: PropsByKey,
    overrides: CadSheetLevelsRead,
    project_slab: ProjectSlab | None = None,
    slabs: Sequence[SlabInput] = (),
    partition: PartitionContext | None = None,
    window_heights: Mapping[str, FacadeWindowHeight] | None = None,
    *,
    enable_ar_classification: bool = False,
) -> SheetResult:
    """Конструкции листа с величинами и итоги по группам (вид x толщина x материал).

    `slabs` — части плиты перекрытия листа (одна, а у листа из двух корпусов несколько); их
    добавляют в конец списка и считают как конструкции. Без них (3D-вид, общий вид здания)
    поведение прежнее. `partition` — зоны помещений и принятая высота маячного ряда;
    без него высота перегородок по умолчанию как у остальных стен листа.
    Только в режиме АР кладка свыше 100 до 150 мм ждёт решения даже на листе без зон.
    `window_heights` — высоты окон без `opening_height_mm` по видам фасадов (ADR-0048): в объём
    входят только окна с ПРИНЯТЫМ видом (вычитается пустота `head - sill`); окно с высотой только
    из непринятого вида считается как без высоты, а в предупреждения листа идёт кандидат.
    """
    levels = effective_levels(
        document.heights, overrides, project_slab, enable_ar_classification=enable_ar_classification
    )
    items_all = [*document.constructions, *document.frame_partitions]
    classes = classify_partitions(
        document.constructions,
        props_by_key,
        () if partition is None else partition.zones,
        enable_ar_classification=enable_ar_classification,
    )
    partition_heights = partition_heights_by_id(classes, partition)
    # Неизвестный откос имеет приоритет даже при доказанном маячном ряде с другой стороны.
    review = review_openings(document, partition_heights, props_by_key, levels)
    pending, marker_gaps = review.pending, review.marker_gaps
    skipped = marker_gaps | pending
    excluded_doors = finish_excluded_doors(document, classes, partition, skipped)
    counted = (
        document.model_copy(
            update={"openings": [o for o in document.openings if o.id not in skipped]}
        )
        if skipped
        else document
    )
    known = {c.id: c for c in items_all}
    accepted_spans: dict[str, FacadeWindowHeight] = {}
    candidate_windows = 0
    for opening in counted.openings:
        found = None if window_heights is None else window_heights.get(opening.id)
        if found is None or opening.kind != "window" or opening.opening_height_mm is not None:
            continue
        if found.accepted:
            accepted_spans[opening.id] = found
        else:
            candidate_windows += 1
    by_host: dict[str, list[WallsOpening]] = defaultdict(list)
    for opening in counted.openings:
        owner = masonry_above_door_host(opening, known)
        if owner is not None:
            by_host[owner].append(opening)

    constructions: list[CadConstructionRead] = []
    groups: dict[tuple[CadConstructionKind, float, CadMaterial | None], list[Computed]] = (
        defaultdict(list)
    )
    check_count = 0
    height_missing_count = 0
    for item in items_all:
        props, accepted = props_by_key.get(item.id, (CadConstructionProps(), False))
        material = effective_material(item, props)
        computed = compute_construction(
            item,
            by_host.get(item.id, []),
            props,
            levels,
            material,
            partition_heights.get(item.id),
            accepted_spans,
        )
        if computed.status == "thickness_check":
            check_count += 1
        elif computed.status == "height_missing":
            height_missing_count += 1
        elif computed.group_thickness_mm is not None:
            groups[(item.kind, computed.group_thickness_mm, material.value)].append(computed)
        constructions.append(
            CadConstructionRead(
                id=item.id,
                kind=item.kind,
                source_layers=item.source_layers,
                polygon=item.polygon,
                centroid=item.centroid,
                bbox=item.bbox,
                area_plan_m2=round(item.area_plan_mm2 / _MM2_IN_M2, 4),
                thickness_measured_mm=item.thickness_measured_mm,
                thickness_nominal_mm=item.thickness_nominal_mm,
                thickness_status=item.thickness_status,
                computed=computed.read(),
                props=props,
                material=material,
                accepted=accepted,
            )
        )
    for slab in slabs:
        # Параметры не основной части плиты (`slab-N`), пока своих нет, - как у основной (`slab`);
        # принятие не наследуется: каждую часть принимает человек отдельно.
        own_entry = props_by_key.get(slab.id)
        inherited = own_entry or props_by_key.get(SLAB_ID)
        slab_props = inherited[0] if inherited else CadConstructionProps()
        slab_accepted = own_entry[1] if own_entry else False
        slab_material = _slab_material(slab_props)
        slab_computed = compute_slab(slab, slab_props, levels)
        if slab_computed.status == "thickness_check":
            check_count += 1
        elif slab_computed.thickness_mm is not None:
            groups[("floor_slab", slab_computed.thickness_mm, slab_material.value)].append(
                slab_computed
            )
        constructions.append(
            slab_read(slab, slab_computed, slab_props, slab_material, slab_accepted)
        )

    def order(key: tuple[CadConstructionKind, float, CadMaterial | None]) -> tuple[int, float, str]:
        return (KIND_ORDER.index(key[0]), key[1], key[2] or "")

    lintel_groups, lintels_without_volume = compute_lintels(
        document,
        items_all,
        props_by_key,
        levels,
        partition_heights,
        accepted_spans,
        review,
    )
    infill = compute_window_infill(
        counted.openings, items_all, props_by_key, levels, partition_heights, accepted_spans
    )
    lintel_element: CadGroupElement = "lintel"
    lintel_totals = [
        CadConstructionGroupRead(
            kind=LINTEL_GROUP_KIND,
            element=lintel_element,
            thickness_mm=thickness,
            material=LINTEL_GROUP_MATERIAL,
            count=len(group.widths_mm),
            length_m=round(math.fsum(group.widths_mm) / 1000, 3),
            wall_area_m2=0.0,
            volume_m3=round(math.fsum(group.volumes_m3), 4),
        )
        for thickness, group in sorted(lintel_groups.items())
    ]
    totals = [
        CadConstructionGroupRead(
            kind=kind,
            thickness_mm=thickness,
            material=material,
            count=len(items),
            length_m=round(math.fsum(c.length_m or 0.0 for c in items), 3),
            wall_area_m2=round(math.fsum(c.wall_area_m2 or 0.0 for c in items), 3),
            volume_m3=(
                None
                if kind == "frame_partition"
                else round(math.fsum(c.volume_m3 or 0.0 for c in items), 4)
            ),
            area_m2=(
                round(math.fsum(c.area_m2 or 0.0 for c in items), 3)
                if kind == "floor_slab"
                else None
            ),
        )
        for (kind, thickness, material), items in sorted(
            groups.items(), key=lambda kv: order(kv[0])
        )
    ]
    # Перемычки — сразу после групп монолита, перед каркасными перегородками и плитой.
    after_monolith = next(
        (
            i
            for i, total in enumerate(totals)
            if KIND_ORDER.index(total.kind) > KIND_ORDER.index("monolith_column")
        ),
        len(totals),
    )
    totals[after_monolith:after_monolith] = lintel_totals
    openings = [
        CadOpeningRead(
            id=o.id,
            kind=o.kind,
            status=(
                "no_data"
                if o.id in pending or (o.kind == "door" and door_height_mm(o, levels) is None)
                else o.status
            ),
            host_id=o.host_id,
            adjacent_ids=o.adjacent_ids,
            width_mm=o.width_mm,
            width_source=o.width_source,
            thickness_mm=o.thickness_mm,
            block_name=o.block_name,
            handle=o.handle,
            center=o.center,
            marker_row_gap=o.id in marker_gaps,
            door_height_mm=door_height_mm(o, levels) if o.kind == "door" else None,
        )
        for o in document.openings
    ]
    counted_doors = tuple(
        o
        for o in openings
        if o.kind == "door"
        and o.status != "no_data"
        and not o.marker_row_gap
        and o.id not in excluded_doors
    )
    summary = CadConstructionsSummaryRead(
        total_count=len(items_all) + len(slabs),
        thickness_check_count=check_count,
        height_missing_count=height_missing_count,
        unaccounted_gap_openings=sum(
            1
            for o in document.openings
            if o.kind != "door"
            and o.id not in marker_gaps
            and (o.id in pending or not has_opening_height(o, accepted_spans))
        ),
        door_openings_without_host=sum(
            1
            for o in counted.openings
            if o.kind == "door" and (o.host_id is None or o.host_id not in known)
        ),
        lintels_without_volume=lintels_without_volume,
        apartment_partition_count=sum(
            1
            for c in constructions
            if c.computed.height_basis == "apartment_partition" and c.computed.height_mm is not None
        ),
        door_count=len(counted_doors),
        doors_excluded_without_finish=len(excluded_doors),
        window_infill_count=infill.count,
        window_infill_length_m=round(infill.length_mm / 1000, 3),
        window_infill_area_m2=round(infill.area_mm2 / _MM2_IN_M2, 3),
    )
    opening_warnings = list(review.warnings)
    offset = levels.opening_floor_z_mm - levels.base_z_mm
    if (
        offset
        and not levels.opening_floor_conflict
        and any(
            o.kind == "gap" or (o.kind == "door" and o.status != "no_data")
            for o in counted.openings
        )
    ):
        origin = document.heights.floor_finish_status
        assumed = levels.floor_finish_mm is None or origin not in ("observed", "manual", "derived")
        note = " (допущение)" if assumed else ""
        opening_warnings.append(
            (
                "opening_floor_offset",
                f"Верх дверей и разрывов отсчитывается от чистого пола: "
                f"{offset:+d} мм относительно базы стены{note}.",
            )
        )
    return SheetResult(
        heights=heights_read(
            document.heights, levels, None if partition is None else partition.height
        ),
        constructions=constructions,
        openings=openings,
        counted_doors=counted_doors,
        totals=totals,
        summary=summary,
        partition_warnings=[
            *partition_warnings(partition, partition_heights, props_by_key),
            *opening_warnings,
            *([without_finish_warning(len(excluded_doors))] if without_finish(partition) else []),
            *(
                [(WINDOW_HEIGHT_UNKNOWN, WINDOW_HEIGHT_UNKNOWN_MESSAGE)]
                if windows_without_height(document.openings, accepted_spans)
                else []
            ),
            *(
                [
                    (
                        FACADE_WINDOWS_CANDIDATE,
                        "Есть окна с высотой по фасаду, но вид фасада не принят "
                        f"({candidate_windows}): в объём кладки они не вычтены. "
                        "Примите вид во вкладке «Фасады».",
                    )
                ]
                if candidate_windows
                else []
            ),
        ],
    )


# --------------------------------------------------------------------------- перенос параметров

# Допустимое изменение площади конструкции между пересчётами при переносе параметров.
CARRY_AREA_RATIO_MIN: Final = 0.5
CARRY_AREA_RATIO_MAX: Final = 2.0
_NOMINAL_TOLERANCE_MM: Final = 1e-6


def _in_ring(point: tuple[float, float], ring: list[list[float]]) -> bool:
    """Точка в кольце: чётно-нечётное правило (луч вправо)."""
    x, y = point
    inside = False
    n = len(ring)
    for i in range(n):
        x0, y0 = ring[i][0], ring[i][1]
        x1, y1 = ring[(i + 1) % n][0], ring[(i + 1) % n][1]
        if (y0 > y) != (y1 > y) and x < x0 + (y - y0) * (x1 - x0) / (y1 - y0):
            inside = not inside
    return inside


def _in_polygon(point: list[float], polygon: WallsPolygon) -> bool:
    """Точка внутри внешнего кольца и вне отверстий."""
    if len(point) < 2 or len(polygon.shell) < 3:
        return False
    pt = (point[0], point[1])
    if not _in_ring(pt, polygon.shell):
        return False
    return not any(len(hole) >= 3 and _in_ring(pt, hole) for hole in polygon.holes)


def point_in_constructions(point: list[float], constructions: Sequence[WallsConstruction]) -> bool:
    """Точка плана внутри контура хотя бы одной конструкции."""
    return any(_in_polygon(point, item.polygon) for item in constructions)


def _polygon_area_mm2(polygon: WallsPolygon) -> float:
    if len(polygon.shell) < 3:
        return 0.0
    holes = math.fsum(_ring_area_mm2(hole) for hole in polygon.holes if len(hole) >= 3)
    return max(0.0, _ring_area_mm2(polygon.shell) - holes)


def _same_nominal(old: float | None, new: float | None) -> bool:
    if old is None or new is None:
        return old is None and new is None
    return abs(old - new) <= _NOMINAL_TOLERANCE_MM


def is_same_construction(old: WallsConstruction, new: WallsConstruction) -> bool:
    """Старая и новая конструкция — вероятно, одна и та же стена после пересчёта.

    Тот же вид и номинальная толщина (обе не определены — тоже равны), центроид одной лежит внутри
    контура другой (отверстия не считаются), площади отличаются не более чем вдвое.
    """
    if old.kind != new.kind or not _same_nominal(
        old.thickness_nominal_mm, new.thickness_nominal_mm
    ):
        return False
    old_area = _polygon_area_mm2(old.polygon)
    new_area = _polygon_area_mm2(new.polygon)
    if old_area <= 0.0 or new_area <= 0.0:
        return False
    if not CARRY_AREA_RATIO_MIN <= new_area / old_area <= CARRY_AREA_RATIO_MAX:
        return False
    return _in_polygon(old.centroid, new.polygon) or _in_polygon(new.centroid, old.polygon)


def match_orphan_props(
    orphans: Mapping[str, WallsConstruction],
    props: PropsByKey,
    current: Sequence[WallsConstruction],
    occupied: Collection[str],
) -> dict[str, str]:
    """Осиротевший адрес -> адрес конструкции текущего файла; неоднозначное пропускается.

    `orphans` — старая геометрия осиротевших адресов, `props` — их параметры, `occupied` — адреса
    текущих конструкций, у которых уже есть своя запись (перезаписывать её нельзя). Перенос, только
    если кандидат ровно один; несколько сирот на одну конструкцию (слияние) переносятся, лишь когда
    их параметры и признак принятия совпадают.
    """
    targets: dict[str, list[str]] = defaultdict(list)
    for key, old in orphans.items():
        candidates = [c.id for c in current if is_same_construction(old, c)]
        if len(candidates) == 1 and candidates[0] not in occupied and key in props:
            targets[candidates[0]].append(key)
    moves: dict[str, str] = {}
    for target, keys in targets.items():
        first = props[keys[0]]
        if all(props[key] == first for key in keys):
            moves.update(dict.fromkeys(keys, target))
    return moves
