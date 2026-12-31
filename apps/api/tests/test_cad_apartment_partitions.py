"""Внутриквартирные перегородки: классификация, высота маячного ряда, 3D, якорь вопроса.

Ожидаемые числа выписаны руками: высота этажа 3000, плита 200 -> стена 2800; маячный ряд 188;
объём перегородки = длина x толщина x высота.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.dev import DEV_USER_ID
from app.contracts.cad_constructions import (
    CadConstructionProps,
    CadSheetFloorTitle,
    WallsConstruction,
    WallsDocument,
)
from app.contracts.cad_floor3d import WallsFloorExtras
from app.models import DocQuestionAnswer
from app.services import cad_constructions as calc
from app.services import cad_floor3d as f3d
from app.services import cad_partitions
from app.services.consistency.doc_questions import DocQuestionCode, question_by_code
from tests.conftest import make_context
from tests.doc_questions_support import make_project
from tests.test_cad_constructions_calc import NO_LEVELS, construction, document, opening
from tests.test_cad_floor3d import BASE, raw_document, raw_extras
from tests.test_consistency_doc_search import page, result_of

CODE = DocQuestionCode
PARTITION_ID = "pppppppppppp"
ANSWER_ID = uuid.UUID("11111111-1111-1111-1111-111111111111")
HEIGHT = calc.PartitionHeight(188, "observed", ANSWER_ID, "АР ПЗ.pdf", 4, "высотой 188 мм")
# Перегородка 80 мм между двумя помещениями: x от 2960 до 3040.
THIN_SHELL = [[2960.0, 0.0], [3040.0, 0.0], [3040.0, 2000.0], [2960.0, 2000.0]]


def room(
    kind: str, apartment_no: str | None, x0: float, x1: float, room_type: str | None = None
) -> calc.PartitionZone:
    return calc.PartitionZone(
        kind, apartment_no, [[x0, 0.0], [x1, 0.0], [x1, 2000.0], [x0, 2000.0]], room_type
    )


LEFT_12 = room("room_apartment", "12", 0.0, 2960.0)
RIGHT_12 = room("room_apartment", "12", 3040.0, 6000.0)
RIGHT_13 = room("room_apartment", "13", 3040.0, 6000.0)
RIGHT_MOP = room("room_mop", None, 3040.0, 6000.0)
LEFT_LIVING = room("room_apartment", "12", 0.0, 2960.0, "living")
RIGHT_LIVING = room("room_apartment", "12", 3040.0, 6000.0, "living")
RIGHT_BATH = room("room_apartment", "12", 3040.0, 6000.0, "bath")
RIGHT_WC = room("room_apartment", "12", 3040.0, 6000.0, "wc")
RIGHT_SHAFT = room("room_mop", None, 3040.0, 6000.0, "shaft")


def thin(
    *, key: str = PARTITION_ID, nominal: float | None = 80.0, kind: str = "masonry"
) -> dict[str, Any]:
    item = construction(key, kind=kind, nominal=nominal, axis=2000.0)
    item["polygon"] = {"shell": THIN_SHELL, "holes": []}
    item["area_plan_mm2"] = 160_000.0
    return item


def wall(**kwargs: Any) -> WallsConstruction:
    return WallsConstruction.model_validate(thin(**kwargs))


def props(**fields: Any) -> CadConstructionProps:
    return CadConstructionProps(**fields)


# ------------------------------------------------------------------ классификация


@pytest.mark.parametrize(
    ("zones", "expected"),
    [
        ([LEFT_12, RIGHT_12], True),  # две комнаты одной квартиры
        ([LEFT_12, RIGHT_MOP], False),  # квартира и МОП
        ([LEFT_12, RIGHT_13], False),  # две квартиры
        ([LEFT_12], False),  # с другой стороны нет зоны: назначение неизвестно
        ([], False),  # зон нет
        ([room("room_apartment", None, 0.0, 2960.0)], False),  # номера квартиры нет
        ([room("room_apartment", "12", 0.0, 2000.0)], False),  # зона дальше 150 мм
    ],
)
def test_classification_by_touched_zones(zones: list[calc.PartitionZone], expected: bool) -> None:
    assert calc.is_apartment_partition(wall(), props(), zones) is expected


def test_zone_within_reach_150_counts_as_touching() -> None:
    near = room("room_apartment", "12", 0.0, 2960.0 - 140.0)
    assert calc.is_apartment_partition(wall(), props(), [near, RIGHT_12]) is True


def test_thickness_over_100_is_not_a_partition() -> None:
    assert calc.is_apartment_partition(wall(nominal=200.0), props(), [LEFT_12, RIGHT_12]) is False
    assert calc.is_apartment_partition(wall(nominal=100.0), props(), [LEFT_12, RIGHT_12]) is True
    assert calc.is_apartment_partition(wall(nominal=None), props(), [LEFT_12, RIGHT_12]) is False


@pytest.mark.parametrize("kind", ["monolith_wall", "monolith_pylon", "frame_partition"])
def test_only_masonry_is_a_partition(kind: str) -> None:
    assert calc.is_apartment_partition(wall(kind=kind), props(), [LEFT_12, RIGHT_12]) is False


@pytest.mark.parametrize(
    ("purpose", "expected"),
    [
        ("mop", False),
        ("external", False),
        ("inter_apartment", False),
        ("shaft", False),
        ("interior", True),
        ("other", True),
        (None, True),
    ],
)
def test_manual_purpose_cancels_the_rule_except_interior(
    purpose: str | None, expected: bool
) -> None:
    assert calc.is_apartment_partition(wall(), props(purpose=purpose), [LEFT_12, RIGHT_12]) is (
        expected
    )


# ------------------------------------------------------------------ санузлы и шахты


@pytest.mark.parametrize(
    ("zones", "expected"),
    [
        ([LEFT_LIVING, RIGHT_LIVING], "apartment_partition"),  # две жилые комнаты
        ([LEFT_LIVING, RIGHT_BATH], "bathroom_wall"),  # комната и ванная
        ([LEFT_LIVING, RIGHT_WC], "bathroom_wall"),  # комната и туалет
        ([LEFT_LIVING], "partition_unresolved"),
        ([RIGHT_LIVING], "partition_unresolved"),
        ([LEFT_LIVING, RIGHT_MOP], None),  # квартира и МОП - не квартирная
        ([LEFT_LIVING, room("room_mop", None, 3040, 6000, "corridor")], None),
        ([LEFT_LIVING, RIGHT_SHAFT], None),  # без флага классификация шахт выключена
        ([LEFT_12], "partition_unresolved"),
        ([room("room_apartment", "12", 0.0, 2000.0)], None),  # зона дальше 150 мм: пустота с обеих
    ],
)
def test_classify_partition_bathroom_shaft_and_beacon_row(
    zones: list[calc.PartitionZone], expected: str | None
) -> None:
    assert calc.classify_partition(wall(), props(), zones) == expected


def test_wall_with_both_sides_empty_is_not_a_partition() -> None:
    far = [room("room_apartment", "12", 0.0, 1000.0), room("room_apartment", "12", 5000.0, 6000.0)]
    assert calc.classify_partition(wall(), props(), far) is None


@pytest.mark.parametrize("nominal", [80, 100])
@pytest.mark.parametrize("shaft", ["shaft", "lift_shaft", "void"])
def test_shaft_enclosure_gets_sheet_height_independently_of_winding(
    nominal: int, shaft: str
) -> None:
    item = thin(nominal=nominal)
    item["polygon"]["shell"] = list(reversed(THIN_SHELL))
    zones = [LEFT_LIVING, room("room_mop", None, 3040, 6000, shaft)]
    context = calc.PartitionContext(zones, HEIGHT)
    result = calc.compute_sheet(
        document([item]), {}, NO_LEVELS, partition=context, enable_ar_classification=True
    )
    computed = result.constructions[0].computed
    assert (computed.height_basis, computed.height_mm) == ("shaft_enclosure", 2800)
    assert computed.sources.height == "assumption"
    assert result.summary.apartment_partition_count == 0


@pytest.mark.parametrize(
    ("zones", "expected"),
    [
        ([LEFT_LIVING], "partition_unresolved"),
        ([RIGHT_LIVING], "partition_unresolved"),
        ([RIGHT_MOP], "partition_unresolved"),
        ([RIGHT_SHAFT], "partition_unresolved"),
        ([LEFT_LIVING, RIGHT_MOP], None),
        ([LEFT_LIVING, RIGHT_12], "apartment_partition"),
        ([LEFT_LIVING, RIGHT_SHAFT, RIGHT_MOP], "partition_unresolved"),
        ([room("lift_shaft", None, 0, 2960), RIGHT_MOP], "shaft_enclosure"),
    ],
)
def test_ar_shaft_requires_explicit_evidence(
    zones: list[calc.PartitionZone], expected: str | None
) -> None:
    actual = calc.classify_partition(wall(), props(), zones, enable_ar_classification=True)
    assert actual == expected


def test_manual_shaft_still_requires_a_thin_section() -> None:
    purpose = props(purpose="shaft")
    assert calc.classify_partition(wall(), purpose, [LEFT_LIVING]) is None
    assert (
        calc.classify_partition(wall(), purpose, [LEFT_LIVING], enable_ar_classification=True)
        == "shaft_enclosure"
    )
    for nominal, measured in ((100, 120), (120, 100)):
        item = wall(nominal=nominal).model_copy(update={"thickness_measured_mm": measured})
        for fields in (props(), purpose):
            assert (
                calc.classify_partition(
                    item, fields, [LEFT_LIVING, RIGHT_SHAFT], enable_ar_classification=True
                )
                == "partition_unresolved"
            )


@pytest.mark.parametrize("nominal", [101, 120, 150])
@pytest.mark.parametrize("zones", [[], [LEFT_LIVING], [LEFT_LIVING, RIGHT_LIVING]])
def test_thicker_partition_waits_for_an_explicit_height(
    nominal: int, zones: list[calc.PartitionZone]
) -> None:
    doc = document([thin(nominal=nominal)])
    context = calc.PartitionContext(zones, HEIGHT)
    assert calc.classify_partition(doc.constructions[0], props(), zones) is None
    legacy = calc.compute_sheet(doc, {}, NO_LEVELS, partition=context)
    wall_height = legacy.constructions[0].computed
    assert (wall_height.height_basis, wall_height.height_mm) == ("sheet", 2800)
    assert legacy.totals and wall_height.volume_m3 is not None
    result = calc.compute_sheet(
        doc, {}, NO_LEVELS, partition=context, enable_ar_classification=True
    )
    computed = result.constructions[0].computed
    assert computed.height_basis == "partition_unresolved"
    assert computed.height_mm is computed.volume_m3 is computed.wall_area_m2 is None
    assert not result.totals
    manual = {PARTITION_ID: (props(height_override_mm=2400), False)}
    resolved = calc.compute_sheet(
        doc, manual, NO_LEVELS, partition=context, enable_ar_classification=True
    )
    chosen = resolved.constructions[0].computed
    assert (chosen.height_basis, chosen.height_mm) == ("manual", 2400)


@pytest.mark.parametrize("source", ["assumption", "norm_assumption", "inferred", "default"])
def test_assumption_is_never_a_confirmed_height(source: str) -> None:
    assert cad_partitions.resolution_source(source) == "skill_assumption"
    doc = document([thin()], heights_patch={"slab_status": source})
    legacy = calc.effective_levels(doc.heights, NO_LEVELS)
    assert legacy.wall_height_source == ("assumption" if source == "assumption" else "derived")
    levels = calc.effective_levels(doc.heights, NO_LEVELS, enable_ar_classification=True)
    assert cad_partitions.resolution_source(levels.wall_height_source) == "skill_assumption"


def test_height_source_is_explicit() -> None:
    assert cad_partitions.resolution_source("manual") == "confirmed"
    assert cad_partitions.resolution_source("document") == "auto_parsed"
    assert cad_partitions.resolution_source("derived_stack") == "rule_derived"
    assert cad_partitions.resolution_source("ai_coordination") == "ai_resolved"
    assert cad_partitions.resolution_source(None) is None
    with pytest.raises(ValueError, match="Неизвестный источник"):
        cad_partitions.map_cad_value_source("missing")


def test_short_piece_without_probes_is_not_proof_of_a_marker_row() -> None:
    item = thin()
    item["polygon"]["shell"] = [[2960, 0], [3040, 0], [3040, 250], [2960, 250]]
    result = calc.compute_sheet(
        document([item]), {}, NO_LEVELS, partition=calc.PartitionContext([LEFT_LIVING], HEIGHT)
    )
    computed = result.constructions[0].computed
    assert computed.height_basis == "partition_unresolved" and computed.height_mm is None


def test_side_is_empty_when_most_probes_are_outside_zones() -> None:
    # Зона справа закрывает только нижнюю треть стены: 1 проба из 3 - зона, 2 - пустота.
    partial = calc.PartitionZone(
        "room_apartment", "12", [[3040.0, 0.0], [6000.0, 0.0], [6000.0, 600.0], [3040.0, 600.0]]
    )
    assert (
        calc.classify_partition(wall(), props(), [LEFT_LIVING, partial]) == "partition_unresolved"
    )
    # Закрывает две трети (две пробы из трёх): сторона с зоной.
    most = calc.PartitionZone(
        "room_apartment", "12", [[3040.0, 0.0], [6000.0, 0.0], [6000.0, 1200.0], [3040.0, 1200.0]]
    )
    assert calc.classify_partition(wall(), props(), [LEFT_LIVING, most]) == "apartment_partition"


# Перегородка 5600 x 80 мм с выступом-нишей на правом конце: грани 5600, 5520, 500 и 420 мм.
NICHE_SHELL = [
    [0.0, 0.0],
    [5600.0, 0.0],
    [5600.0, 500.0],
    [5520.0, 500.0],
    [5520.0, 80.0],
    [0.0, 80.0],
]


def niche_wall() -> WallsConstruction:
    item = thin()
    item["polygon"] = {"shell": NICHE_SHELL, "holes": []}
    return WallsConstruction.model_validate(item)


def block(apartment_no: str, x1: float, y0: float, y1: float) -> calc.PartitionZone:
    return calc.PartitionZone(
        "room_apartment", apartment_no, [[0.0, y0], [x1, y0], [x1, y1], [0.0, y1]], "living"
    )


def test_long_partition_with_short_empty_niche_face_is_beacon_row() -> None:
    # Комнаты по обе стороны до x=5400: у ниши справа пусто только одна грань в 500 мм из ~12 м.
    zones = [block("12", 6000.0, -3000.0, -40.0), block("12", 5400.0, 120.0, 3000.0)]
    assert calc.classify_partition(niche_wall(), props(), zones) == "apartment_partition"


def test_wall_with_most_face_length_without_zones_does_not_prove_a_shaft() -> None:
    # Зона только снизу: грани сверху и у ниши (5520 + 500 + 420 мм) без зон - больше половины.
    zones = [block("12", 6000.0, -3000.0, -40.0)]
    assert calc.classify_partition(niche_wall(), props(), zones) == "partition_unresolved"


def test_bathroom_wall_gets_full_height_with_reason() -> None:
    result = sheet(partition=calc.PartitionContext([LEFT_LIVING, RIGHT_BATH], HEIGHT))
    computed = result.constructions[0].computed
    assert (computed.height_mm, computed.height_basis, computed.sources.height) == (
        2800,
        "bathroom_wall",
        "assumption",
    )
    assert computed.wall_area_m2 == pytest.approx(2.0 * 2.8)
    assert result.summary.apartment_partition_count == 0
    assert result.partition_warnings == []


def test_bathroom_wall_has_no_warning_without_answer() -> None:
    result = sheet(partition=calc.PartitionContext([LEFT_LIVING, RIGHT_BATH], None))
    assert result.partition_warnings == []
    assert result.constructions[0].computed.height_basis == "bathroom_wall"


def test_manual_height_and_purpose_beat_bathroom_and_shaft_rules() -> None:
    zones = [LEFT_LIVING, RIGHT_BATH]
    context = calc.PartitionContext(zones, HEIGHT)
    manual = sheet({PARTITION_ID: (props(height_override_mm=1500), False)}, partition=context)
    assert (
        manual.constructions[0].computed.height_mm,
        manual.constructions[0].computed.height_basis,
    ) == (1500, "manual")
    for purpose in ("external", "shaft", "inter_apartment", "mop"):
        assert calc.classify_partition(wall(), props(purpose=purpose), zones) is None
        plain = sheet({PARTITION_ID: (props(purpose=purpose), False)}, partition=context)
        assert plain.constructions[0].computed.height_basis == "sheet"


# ------------------------------------------------------------------ высота и объём


def sheet(
    props_by_key: dict[str, tuple[CadConstructionProps, bool]] | None = None,
    *,
    partition: calc.PartitionContext | None,
    openings: list[dict[str, Any]] | None = None,
) -> calc.SheetResult:
    doc = document([thin()], openings)
    return calc.compute_sheet(doc, props_by_key or {}, NO_LEVELS, partition=partition)


ZONES = [LEFT_12, RIGHT_12]


def test_height_priority_manual_then_beacon_row_without_sheet_fallback() -> None:
    context = calc.PartitionContext(ZONES, HEIGHT)
    beacon = sheet(partition=context).constructions[0].computed
    assert (beacon.height_mm, beacon.height_basis, beacon.sources.height) == (
        188,
        "apartment_partition",
        "observed",
    )
    manual = sheet({PARTITION_ID: (props(height_override_mm=300), False)}, partition=context)
    manual_computed = manual.constructions[0].computed
    assert (manual_computed.height_mm, manual_computed.height_basis) == (300, "manual")
    assert manual_computed.sources.height == "manual"
    plain = sheet(partition=calc.PartitionContext(ZONES, None)).constructions[0].computed
    assert (plain.height_mm, plain.height_basis, plain.sources.height) == (
        None,
        "apartment_partition",
        None,
    )
    assert plain.status == "height_missing"
    assert plain.volume_m3 is None and plain.wall_area_m2 is None
    assert sheet(partition=None).constructions[0].computed.height_mm == 2800


def test_beacon_row_volume_and_area_for_188() -> None:
    result = sheet(partition=calc.PartitionContext(ZONES, HEIGHT))
    computed = result.constructions[0].computed
    assert computed.volume_m3 == pytest.approx(
        2000 * 80 * 188 / 1e9, abs=5e-5
    )  # округление до 4 знаков
    assert computed.wall_area_m2 == pytest.approx(2.0 * 0.188)
    assert result.summary.apartment_partition_count == 1
    assert result.heights.apartment_partition_height is not None
    assert result.heights.apartment_partition_height.height_mm == 188
    assert result.partition_warnings == []


def test_opening_above_part_is_zero_when_beacon_row_is_below_the_door() -> None:
    door = opening("d1", PARTITION_ID, width=800.0)
    with_door = sheet(partition=calc.PartitionContext(ZONES, HEIGHT), openings=[door])
    without = sheet(partition=calc.PartitionContext(ZONES, HEIGHT))
    assert with_door.constructions[0].computed.volume_m3 == pytest.approx(
        without.constructions[0].computed.volume_m3 or 0.0
    )
    assert with_door.constructions[0].computed.wall_area_m2 == pytest.approx(2.0 * 0.188)


def test_monolith_lintels_over_beacon_row_partition_give_no_volume() -> None:
    door = opening("d1", PARTITION_ID, width=800.0)
    door["lintel"] = [[100.0, 0.0], [900.0, 0.0], [900.0, 80.0], [100.0, 80.0]]
    door["lintel_material"] = "monolith"
    result = sheet(partition=calc.PartitionContext(ZONES, HEIGHT), openings=[door])
    assert [g for g in result.totals if g.element == "lintel"] == []


def test_warning_height_unknown_without_answer() -> None:
    result = sheet(partition=calc.PartitionContext(ZONES, None))
    assert [code for code, _ in result.partition_warnings] == ["apartment_partition_height_unknown"]
    assert result.totals == []
    assert result.summary.height_missing_count == 1
    assert result.summary.apartment_partition_count == 0
    assert result.heights.apartment_partition_height is None


def test_no_warning_when_there_are_no_candidates_or_no_context() -> None:
    assert sheet(partition=calc.PartitionContext([], None)).partition_warnings == []
    assert sheet(partition=None).partition_warnings == []
    manual = {PARTITION_ID: (props(height_override_mm=188), False)}
    assert sheet(manual, partition=calc.PartitionContext(ZONES, None)).partition_warnings == []


def test_warning_zones_missing_when_answer_accepted_but_no_apartment_zones() -> None:
    result = sheet(partition=calc.PartitionContext([RIGHT_MOP], HEIGHT))
    assert [code for code, _ in result.partition_warnings] == ["apartment_zones_missing"]
    assert result.constructions[0].computed.height_mm == 2800


def test_manual_height_limit_is_100() -> None:
    assert CadConstructionProps(height_override_mm=188).height_override_mm == 188
    with pytest.raises(ValueError, match="greater than or equal to 100"):
        CadConstructionProps(height_override_mm=99)


# ------------------------------------------------------------------ 3D этажа


def build_3d(partition: calc.PartitionContext | None, **prop_fields: Any) -> Any:
    raw = raw_document()
    wall_raw = raw["constructions"][0]
    wall_raw["polygon"] = {"shell": THIN_SHELL, "holes": []}
    wall_raw["thickness_nominal_mm"] = 80.0
    wall_raw["thickness_measured_mm"] = 80.0
    raw["openings"][0]["host_id"] = "aaaaaaaaaaaa"
    extras = raw_extras()
    extras["openings"][0]["leaf"] = [[500.0, 30.0], [1500.0, 30.0], [1500.0, 50.0], [500.0, 50.0]]
    entries = {"aaaaaaaaaaaa": (CadConstructionProps(**prop_fields), False)} if prop_fields else {}
    return f3d.build_floor3d(
        WallsDocument.model_validate(raw),
        WallsFloorExtras.model_validate(extras),
        props_by_key=entries,
        overrides=NO_LEVELS,
        project_slab=None,
        hole_decisions={},
        door_zones=[],
        partition=partition,
    )


def wall_of(model: Any) -> Any:
    return next(w for w in model.walls if w.construction_key == "aaaaaaaaaaaa")


def test_floor3d_partition_top_is_base_plus_beacon_row_and_has_no_reaches_top_warning() -> None:
    model = build_3d(calc.PartitionContext(ZONES, HEIGHT))
    partition = wall_of(model)
    assert (partition.z_bottom_mm, partition.z_top_mm) == (BASE, BASE + 188)
    assert partition.height_basis == "apartment_partition"
    # Остальные стены этажа - на высоту листа.
    other = next(w for w in model.walls if w.construction_key == "bbbbbbbbbbbb")
    assert (other.z_top_mm, other.height_basis) == (BASE + 2800, "sheet")
    assert "opening_reaches_wall_top" not in {w.code for w in model.warnings}
    assert model.lintels == []
    # дверь в маячном ряду (соседей, кроме хозяина, нет) - разрыв выкладки: полотна нет
    assert model.doors == []
    assert model.heights.apartment_partition_height is not None


@pytest.mark.parametrize("height", [None, HEIGHT])
def test_incomplete_room_coverage_needs_its_own_decision(
    height: calc.PartitionHeight | None,
) -> None:
    context = calc.PartitionContext([LEFT_LIVING], height)
    result = sheet(partition=context, openings=[opening("d1", PARTITION_ID, width=800.0)])
    computed = result.constructions[0].computed
    assert computed.length_m == 2 and computed.status == "height_missing"
    assert computed.height_mm is None and computed.sources.height is None
    assert computed.volume_m3 is None and computed.wall_area_m2 is None
    assert computed.height_basis == "partition_unresolved"
    assert result.totals == [] and result.counted_doors == ()
    assert result.openings[0].status == "no_data" and not result.openings[0].marker_row_gap
    assert [code for code, _ in result.partition_warnings] == ["partition_unresolved"]
    model = build_3d(context)
    assert wall_of(model).z_top_mm is None and model.doors == [] and model.lintels == []
    assert "partition_unresolved" in {w.code for w in model.warnings}
    manual = sheet({PARTITION_ID: (props(height_override_mm=2500), False)}, partition=context)
    assert manual.partition_warnings == []
    assert manual.constructions[0].computed.height_basis == "manual"
    assert wall_of(build_3d(context, height_override_mm=2500)).z_top_mm == BASE + 2500


def test_floor3d_and_volume_agree_for_bathroom_and_beacon_row() -> None:
    context = calc.PartitionContext([LEFT_LIVING, RIGHT_BATH], HEIGHT)
    model = build_3d(context)
    assert (wall_of(model).z_top_mm, wall_of(model).height_basis) == (BASE + 2800, "bathroom_wall")
    assert model.heights.apartment_partition_height is not None
    computed = sheet(partition=context).constructions[0].computed
    assert (computed.height_mm, computed.height_basis) == (2800, "bathroom_wall")
    # Рядом жилые комнаты: маячный ряд и в 3D, и в объёме.
    model = build_3d(calc.PartitionContext([LEFT_LIVING, RIGHT_LIVING], HEIGHT))
    assert (wall_of(model).z_top_mm, wall_of(model).height_basis) == (
        BASE + 188,
        "apartment_partition",
    )


def test_floor3d_manual_height_beats_beacon_row() -> None:
    model = build_3d(calc.PartitionContext(ZONES, HEIGHT), height_override_mm=1200)
    assert (wall_of(model).z_top_mm, wall_of(model).height_basis) == (BASE + 1200, "manual")


def test_floor3d_without_answer_omits_top_leaf_and_lintel() -> None:
    model = build_3d(calc.PartitionContext(ZONES, None))
    assert wall_of(model).z_top_mm is None
    assert model.doors == [] and model.lintels == []
    assert "apartment_partition_height_unknown" in {w.code for w in model.warnings}


def test_floor3d_without_partition_context_is_unchanged() -> None:
    model = build_3d(None)
    assert wall_of(model).z_top_mm == BASE + 2800
    # Непроверенные отверстия плиты — штатное предупреждение любой модели, не маячного ряда.
    assert {w.code for w in model.warnings} == {"slab_holes_unreviewed"}


# ------------------------------------------------------------------ проём над стеной санузла

BATH_ZONES = [LEFT_LIVING, RIGHT_BATH]
BEACON_ZONES = [LEFT_LIVING, RIGHT_LIVING]
# Второй кусок той же линии стен (y от 2300 до 4300): дальше 150 мм от первого куска.
SECOND_ID = "cccccccccccc"
SECOND_SHELL = [[2960.0, 2300.0], [3040.0, 2300.0], [3040.0, 4300.0], [2960.0, 4300.0]]


def second_piece() -> dict[str, Any]:
    item = thin(key=SECOND_ID)
    item["polygon"] = {"shell": SECOND_SHELL, "holes": []}
    return item


def zones_with_bath_second_piece() -> list[calc.PartitionZone]:
    def box(x0: float, x1: float, room_type: str) -> calc.PartitionZone:
        shell = [[x0, 2300.0], [x1, 2300.0], [x1, 4300.0], [x0, 4300.0]]
        return calc.PartitionZone("room_apartment", "12", shell, room_type)

    return [*BEACON_ZONES, box(0.0, 2960.0, "living"), box(3040.0, 6000.0, "bath")]


def test_door_in_bathroom_wall_has_above_part_in_volume_and_lintel_to_wall_top() -> None:
    context = calc.PartitionContext(BATH_ZONES, HEIGHT)
    door = opening("d1", PARTITION_ID, width=800.0)
    computed = sheet(partition=context, openings=[door]).constructions[0].computed
    assert (computed.height_mm, computed.height_basis) == (2800, "bathroom_wall")
    # (2000 x 2800 + 800 x (2800 - 2100)) x 80 мм
    assert computed.volume_m3 == pytest.approx((2000 * 2800 + 800 * 700) * 80 / 1e9, abs=5e-5)
    model = build_3d(context)
    (lintel,) = model.lintels
    assert (lintel.z_bottom_mm, lintel.z_top_mm) == (BASE + 2100, BASE + 2800)


def test_door_in_beacon_row_has_no_above_part_and_no_lintel() -> None:
    context = calc.PartitionContext(BEACON_ZONES, HEIGHT)
    door = opening("d1", PARTITION_ID, width=800.0)
    computed = sheet(partition=context, openings=[door]).constructions[0].computed
    assert computed.volume_m3 == pytest.approx(2000 * 80 * 188 / 1e9, abs=5e-5)
    assert build_3d(context).lintels == []


def test_door_between_beacon_piece_and_bathroom_piece_has_no_above_part_on_either() -> None:
    context = calc.PartitionContext(zones_with_bath_second_piece(), HEIGHT)
    result = sheet_two_pieces(context, adjacent=[PARTITION_ID, SECOND_ID])
    assert result.openings[0].marker_row_gap is True
    beacon, bath = (c.computed for c in result.constructions)
    assert (beacon.height_basis, bath.height_basis) == ("apartment_partition", "bathroom_wall")
    assert beacon.volume_m3 == pytest.approx(2000 * 80 * 188 / 1e9, abs=5e-5)
    # стена санузла на полную высоту, но откос маячный: надпроёмной части нет
    assert bath.volume_m3 == pytest.approx(2000 * 2800 * 80 / 1e9, abs=5e-5)
    assert [g for g in result.totals if g.element == "lintel"] == []


# ------------------------------------------------------------------ проём маячного ряда

FIRST_3D = "aaaaaaaaaaaa"


def zones_beacon_both_pieces() -> list[calc.PartitionZone]:
    def box(x0: float, x1: float) -> calc.PartitionZone:
        shell = [[x0, 2300.0], [x1, 2300.0], [x1, 4300.0], [x0, 4300.0]]
        return calc.PartitionZone("room_apartment", "12", shell, "living")

    return [*BEACON_ZONES, box(0.0, 2960.0), box(3040.0, 6000.0)]


def build_3d_two_pieces(
    context: calc.PartitionContext,
    *,
    adjacent: list[str],
    entries: dict[str, tuple[CadConstructionProps, bool]] | None = None,
    door_host: str = FIRST_3D,
) -> Any:
    raw = raw_document()
    raw["constructions"][0]["polygon"] = {"shell": THIN_SHELL, "holes": []}
    raw["constructions"][0]["thickness_nominal_mm"] = 80.0
    second = {**raw["constructions"][0], "id": SECOND_ID}
    second["polygon"] = {"shell": SECOND_SHELL, "holes": []}
    raw["constructions"].append(second)
    raw["openings"][0]["host_id"] = door_host
    raw["openings"][0]["adjacent_ids"] = adjacent
    extras = raw_extras()
    extras["openings"][0]["leaf"] = [[500.0, 30.0], [1500.0, 30.0], [1500.0, 50.0], [500.0, 50.0]]
    return f3d.build_floor3d(
        WallsDocument.model_validate(raw),
        WallsFloorExtras.model_validate(extras),
        props_by_key=entries or {},
        overrides=NO_LEVELS,
        project_slab=None,
        hole_decisions={},
        door_zones=[],
        partition=context,
    )


def sheet_two_pieces(
    context: calc.PartitionContext,
    *,
    adjacent: list[str],
    host: str = PARTITION_ID,
    kind: str = "door",
    door_status: str = "ok",
    entries: dict[str, tuple[CadConstructionProps, bool]] | None = None,
    extra: list[dict[str, Any]] | None = None,
) -> calc.SheetResult:
    door = opening("d1", host, kind=kind, status=door_status, width=800.0)
    door["adjacent_ids"] = adjacent
    return calc.compute_sheet(
        document([thin(), second_piece(), *(extra or [])], [door]),
        entries or {},
        NO_LEVELS,
        partition=context,
    )


def test_door_between_two_beacon_pieces_is_a_gap_in_the_row_in_volume() -> None:
    context = calc.PartitionContext(zones_beacon_both_pieces(), HEIGHT)
    result = sheet_two_pieces(context, adjacent=[PARTITION_ID, SECOND_ID])
    (read,) = result.openings
    assert read.marker_row_gap is True
    assert result.summary.door_count == 0
    first, second = (c.computed for c in result.constructions)
    # проём не вычитается и надпроёмной части нет: объём - только блок ряда
    assert first.volume_m3 == pytest.approx(2000 * 80 * 188 / 1e9, abs=5e-5)
    assert second.volume_m3 == pytest.approx(2000 * 80 * 188 / 1e9, abs=5e-5)
    assert first.wall_area_m2 == pytest.approx(2.0 * 0.188)
    assert first.sources.door_height is None
    assert result.summary.door_openings_without_host == 0
    assert [g for g in result.totals if g.element == "lintel"] == []


def test_marker_row_gap_ignores_missing_door_height_and_monolith_lintel() -> None:
    context = calc.PartitionContext(zones_beacon_both_pieces(), HEIGHT)
    door = opening("d1", PARTITION_ID, width=800.0)
    door["adjacent_ids"] = [PARTITION_ID, SECOND_ID]
    door["lintel"] = [[100.0, 0.0], [900.0, 0.0], [900.0, 80.0], [100.0, 80.0]]
    door["lintel_material"] = "monolith"
    result = calc.compute_sheet(
        document(
            [thin(), second_piece()],
            [door],
            heights_patch={"door_height_mm": None, "door_height_status": "missing"},
        ),
        {},
        NO_LEVELS,
        partition=context,
    )
    assert result.openings[0].marker_row_gap is True
    assert {c.computed.status for c in result.constructions} == {"ok"}
    assert result.summary.lintels_without_volume == 0
    assert [g for g in result.totals if g.element == "lintel"] == []


def test_floor3d_door_between_two_beacon_pieces_has_no_leaf_no_lintel_no_warning() -> None:
    context = calc.PartitionContext(zones_beacon_both_pieces(), HEIGHT)
    model = build_3d_two_pieces(context, adjacent=[FIRST_3D, SECOND_ID])
    assert model.doors == []
    assert model.lintels == []
    codes = {w.code for w in model.warnings}
    assert not codes & {"opening_reaches_wall_top", "lintel_missing", "door_height_missing"}
    assert wall_of(model).z_top_mm == BASE + 188


def test_floor3d_door_between_beacon_and_bathroom_pieces_has_no_lintel() -> None:
    context = calc.PartitionContext(zones_with_bath_second_piece(), HEIGHT)
    # хозяин - стена санузла, второй откос - маячный ряд: перемычки над маячным рядом нет
    model = build_3d_two_pieces(context, adjacent=[FIRST_3D, SECOND_ID], door_host=SECOND_ID)
    assert wall_of(model).z_top_mm == BASE + 188
    assert model.lintels == []
    assert model.doors == []


def test_pending_second_jamb_blocks_door_even_with_full_height_host() -> None:
    context = calc.PartitionContext(zones_with_bath_second_piece(), None)
    model = build_3d_two_pieces(context, adjacent=[FIRST_3D, SECOND_ID], door_host=SECOND_ID)
    assert wall_of(model).z_top_mm is None
    assert model.doors == [] and model.lintels == []
    adjacent = [PARTITION_ID, SECOND_ID]
    result = sheet_two_pieces(context, adjacent=adjacent, host=SECOND_ID)
    assert result.summary.door_count == 0
    assert result.openings[0].status == "no_data"
    assert not result.openings[0].marker_row_gap
    first, bath = (c.computed for c in result.constructions)
    assert first.height_mm is None and first.volume_m3 is None
    assert bath.volume_m3 == pytest.approx(2000 * 2800 * 80 / 1e9, abs=5e-5)
    manual = {PARTITION_ID: (props(height_override_mm=2600), False)}
    conflict = sheet_two_pieces(context, adjacent=adjacent, host=SECOND_ID, entries=manual)
    assert [c.computed.height_mm for c in conflict.constructions] == [2600, 2800]
    assert [code for code, _ in conflict.partition_warnings] == ["jamb_height_conflict"]
    assert "d1" in conflict.partition_warnings[0][1]
    assert conflict.summary.door_count == 0 and conflict.counted_doors == ()
    assert conflict.openings[0].status == "no_data" and not conflict.openings[0].marker_row_gap
    assert conflict.constructions[1].computed.volume_m3 == bath.volume_m3


def test_manual_second_jamb_at_host_height_restores_one_door() -> None:
    context = calc.PartitionContext(zones_with_bath_second_piece(), None)
    resolved = sheet_two_pieces(
        context,
        adjacent=[PARTITION_ID, SECOND_ID],
        host=SECOND_ID,
        entries={PARTITION_ID: (props(height_override_mm=2800), False)},
    )
    assert resolved.partition_warnings == []
    assert [c.computed.height_mm for c in resolved.constructions] == [2800, 2800]
    assert resolved.constructions[0].computed.sources.height == "manual"
    assert resolved.summary.door_count == 1
    assert resolved.counted_doors == (resolved.openings[0],)
    assert resolved.openings[0].status == "ok"
    assert resolved.constructions[0].computed.volume_m3 == pytest.approx(0.448)
    assert resolved.constructions[1].computed.volume_m3 == pytest.approx(0.4928)


@pytest.mark.parametrize("host", [PARTITION_ID, SECOND_ID])
def test_unresolved_jamb_beats_confirmed_marker_row_on_opposite_side(host: str) -> None:
    zones = zones_beacon_both_pieces()[:-1]
    context = calc.PartitionContext(zones, HEIGHT)
    result = sheet_two_pieces(context, host=host, adjacent=[PARTITION_ID, SECOND_ID])
    assert [c.computed.height_mm for c in result.constructions] == [188, None]
    assert result.openings[0].status == "no_data"
    assert not result.openings[0].marker_row_gap
    assert result.counted_doors == ()
    model = build_3d_two_pieces(context, adjacent=[FIRST_3D, SECOND_ID])
    assert model.doors == [] and model.lintels == []
    no_answer = sheet_two_pieces(
        calc.PartitionContext(zones), host=host, adjacent=[PARTITION_ID, SECOND_ID]
    )
    assert {code for code, _ in no_answer.partition_warnings} == {
        "partition_unresolved",
        "apartment_partition_height_unknown",
    }


def test_door_in_bathroom_wall_between_two_full_height_pieces_keeps_its_lintel() -> None:
    zones = [*zones_with_bath_second_piece()]
    zones[0:2] = [
        calc.PartitionZone("room_apartment", "12", z.shell, "living" if i == 0 else "bath")
        for i, z in enumerate(BEACON_ZONES)
    ]
    context = calc.PartitionContext(zones, HEIGHT)
    model = build_3d_two_pieces(context, adjacent=[FIRST_3D, SECOND_ID])
    assert {w.construction_key: w.height_basis for w in model.walls if w.kind == "masonry"} == {
        FIRST_3D: "bathroom_wall",
        SECOND_ID: "bathroom_wall",
    }
    (lintel,) = model.lintels
    assert (lintel.z_bottom_mm, lintel.z_top_mm) == (BASE + 2100, BASE + 2800)
    result = sheet_two_pieces(context, adjacent=[PARTITION_ID, SECOND_ID])
    assert result.openings[0].marker_row_gap is False


def test_beacon_jamb_makes_any_opening_kind_a_marker_gap() -> None:
    context = calc.PartitionContext(zones_beacon_both_pieces(), HEIGHT)
    for kind in ("door", "gap", "window"):
        result = sheet_two_pieces(context, adjacent=[PARTITION_ID, SECOND_ID], kind=kind)
        assert result.openings[0].marker_row_gap is True, kind


def test_missing_neighbour_id_does_not_prove_a_full_height_jamb() -> None:
    context = calc.PartitionContext(zones_with_bath_second_piece(), HEIGHT)
    result = sheet_two_pieces(context, adjacent=[SECOND_ID, "bbbbbbbbbbbb"], host=SECOND_ID)
    assert [code for code, _ in result.partition_warnings] == ["jamb_height_missing"]
    assert "d1" in result.partition_warnings[0][1]
    assert result.openings[0].status == "no_data" and not result.openings[0].marker_row_gap
    assert result.summary.door_count == 0 and result.counted_doors == ()
    assert result.constructions[1].computed.volume_m3 == pytest.approx(0.448)


def test_door_beside_non_partition_neighbour_and_full_height_host_is_not_a_marker_gap() -> None:
    context = calc.PartitionContext(zones_with_bath_second_piece(), HEIGHT)
    # За разрывом 800 мм от торца стены санузла (y=4300) стоит колонна 400 × 400.
    column = construction(
        "bbbbbbbbbbbb", kind="monolith_column", nominal=400, area=160000, axis=400
    )
    column["source_layers"] = ["Монолит"]
    column["polygon"]["shell"] = [[2800, 5100], [3200, 5100], [3200, 5500], [2800, 5500]]
    column["bbox"] = [2800, 5100, 3200, 5500]
    column["centroid"] = [3000, 5300]
    result = sheet_two_pieces(
        context, adjacent=[SECOND_ID, "bbbbbbbbbbbb"], host=SECOND_ID, extra=[column]
    )
    assert result.partition_warnings == []
    assert result.constructions[2].computed.height_mm == 2800
    assert result.summary.door_count == 1 and result.counted_doors == (result.openings[0],)
    assert result.openings[0].status == "ok"
    assert result.openings[0].marker_row_gap is False
    bath = result.constructions[1].computed
    assert bath.volume_m3 == pytest.approx((2000 * 2800 + 800 * 700) * 80 / 1e9, abs=5e-5)


def test_marker_gap_needs_accepted_answer_and_no_manual_height_and_a_real_gap() -> None:
    adjacent = [PARTITION_ID, SECOND_ID]
    zones = zones_beacon_both_pieces()
    no_answer = sheet_two_pieces(calc.PartitionContext(zones, None), adjacent=adjacent)
    assert no_answer.openings[0].marker_row_gap is False
    manual = {
        PARTITION_ID: (props(height_override_mm=1500), False),
        SECOND_ID: (props(height_override_mm=1500), False),
    }
    with_manual = sheet_two_pieces(
        calc.PartitionContext(zones, HEIGHT), adjacent=adjacent, entries=manual
    )
    assert with_manual.openings[0].marker_row_gap is False
    no_data = sheet_two_pieces(
        calc.PartitionContext(zones, HEIGHT), adjacent=adjacent, door_status="no_data"
    )
    assert no_data.openings[0].marker_row_gap is False
    assert no_data.summary.door_count == 0
    # разрыв без высоты (`no_data` у gap) - это не отсутствие проёма в контуре
    gap = sheet_two_pieces(
        calc.PartitionContext(zones, HEIGHT), adjacent=adjacent, kind="gap", door_status="no_data"
    )
    assert gap.openings[0].marker_row_gap is True
    assert gap.summary.unaccounted_gap_openings == 0


# ------------------------------------------------------------------ якорь вопроса

POLIGRAN_TEXT = (
    "Внутриквартирные перегородки выполняются подрядчиком в виде выкладки «Маячный ряд» "
    "из камня перегородочного полнотелого «ПОЛИГРАН 80» (ТУ 5741-001) высотой 188 мм."
)


def test_question_is_in_the_catalog_with_range_100_3000() -> None:
    question = question_by_code(CODE.APARTMENT_PARTITION_HEIGHT)
    assert CODE.APARTMENT_PARTITION_HEIGHT.value == "apartment_partition_height"
    assert question.receiver_param == "apartment_partition_height_mm"
    assert (question.min_mm, question.max_mm) == (100, 3000)
    assert question.assumption is None


def test_anchor_finds_188_and_ignores_80_from_the_stone_name() -> None:
    result = result_of([page(POLIGRAN_TEXT, "АР")], CODE.APARTMENT_PARTITION_HEIGHT)
    assert result.status.value == "found"
    assert [c.value.numbers for c in result.candidates] == [(188,)]
    assert "188 мм" in result.candidates[0].quote


def test_anchor_needs_the_partition_context() -> None:
    text = "Высота этажа принята 3000 мм, высотой 2700 мм."
    result = result_of([page(text, "АР")], CODE.APARTMENT_PARTITION_HEIGHT)
    assert result.status.value == "not_found"


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Внутриквартирные перегородки на высоту одного блока. Стены 190 мм.", []),
        ("Маячный ряд. Толщина 130 мм. Высота двери 2100 мм.", []),
        ("Маячный ряд. Стены и перегородки, высотой 2500 мм.", []),
        ("Высота маячного ряда — 0,25 м. Толщина 130 мм.", [250]),
        ("Внутриквартирные перегородки выполняются на высоту 220 мм.", [220]),
        ("Маячный ряд высотой 188 мм. Высота этажа 2800 мм.", [188]),
    ],
)
def test_partition_height_belongs_to_the_row(text: str, expected: list[int]) -> None:
    result = result_of([page(text, "АР")], CODE.APARTMENT_PARTITION_HEIGHT)
    assert [c.value.numbers[0] for c in result.candidates] == expected


# ------------------------------------------------------------------ чтение принятого ответа


async def _answer(
    session: AsyncSession,
    project_id: str,
    *,
    number: int | None,
    source: str = "document",
    code: str = "apartment_partition_height",
    section: str | None = None,
    building: str | None = None,
) -> uuid.UUID:
    row = DocQuestionAnswer(
        project_id=uuid.UUID(project_id),
        question_code=code,
        source=source,
        value=None
        if number is None
        else {"kind": "length_mm", "display": str(number), "numbers": [number]},
        file_name="АР ПЗ.pdf" if source == "document" else None,
        page_index=4 if source == "document" else None,
        quote="высотой 188 мм" if source == "document" else None,
        catalog_version="test",
        confirmed_by=DEV_USER_ID,
        scope_section=section,  # разные области - несколько ответов одного вопроса
        scope_building=building,
    )
    session.add(row)
    await session.commit()
    return row.id


async def test_apartment_partition_height_reads_the_accepted_answer(
    db_session: AsyncSession, build_api: Callable[..., AsyncClient]
) -> None:
    async with build_api(make_context()) as api:
        project_id = await make_project(api)
    pid = uuid.UUID(project_id)
    assert await cad_partitions.apartment_partition_height(db_session, project_id=pid) is None

    # Норматив-допущение, «в проекте нет» и чужой вопрос ответом не считаются.
    await _answer(db_session, project_id, number=150, source="norm_assumption", section="n1")
    await _answer(db_session, project_id, number=None, source="not_in_project", section="n2")
    await _answer(db_session, project_id, number=999, code="slab_thickness")
    assert await cad_partitions.apartment_partition_height(db_session, project_id=pid) is None

    answer_id = await _answer(db_session, project_id, number=188, section="1")
    assert await cad_partitions.apartment_partition_height(db_session, project_id=pid) is None
    title = CadSheetFloorTitle(section="1")
    height = await cad_partitions.apartment_partition_height(
        db_session, project_id=pid, title=title
    )
    assert height is not None
    assert (height.height_mm, height.source, height.answer_id) == (188, "observed", answer_id)
    assert (height.file_name, height.page_index, height.quote) == (
        "АР ПЗ.pdf",
        4,
        "высотой 188 мм",
    )
    manual = await _answer(db_session, project_id, number=190, source="manual", section="2")
    assert (
        await cad_partitions.apartment_partition_height(db_session, project_id=pid, title=title)
        == height
    )
    latest = await cad_partitions.apartment_partition_height(
        db_session, project_id=pid, title=CadSheetFloorTitle(section="2")
    )
    assert latest is not None
    assert (latest.height_mm, latest.source, latest.answer_id) == (190, "manual", manual)


async def test_project_height_cannot_resolve_a_local_conflict(
    db_session: AsyncSession, build_api: Callable[..., AsyncClient]
) -> None:
    async with build_api(make_context()) as api:
        project_id = await make_project(api)

    async def lookup(building: str | None, section: str | None) -> calc.PartitionHeight | None:
        return await cad_partitions.apartment_partition_height(
            db_session,
            project_id=uuid.UUID(project_id),
            title=CadSheetFloorTitle(corps=building, section=section),
        )

    await _answer(db_session, project_id, number=210, building="Б", section="3")
    assert await lookup("А", "3") is None
    assert await lookup("Б", "4") is None
    assert await lookup(None, "3") is None
    local = await lookup("Б", "3")
    assert local is not None and local.height_mm == 210
    await _answer(db_session, project_id, number=188)
    assert await lookup("Б", "3") is None
    assert await lookup("Б", None) is None
    general = await lookup("А", "3")
    assert general is not None and general.height_mm == 188
