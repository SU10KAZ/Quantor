"""Подземная гидроизоляция (ADR-0073, поправка): «по проекту здесь стены или края нет»."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

import pytest
from pydantic import ValidationError

from app.contracts.cad_underground import CadUndergroundPartWrite, CadUndergroundRead
from app.services.cad_underground_measure import UndergroundPart
from app.services.cad_underground_rows import underground_rows
from app.services.cad_underground_sheet import INCOMPLETE
from app.services.cad_zones import PageScale
from tests.cad_underground_support import (
    OTHER,
    SCALE,
    SHEET,
    Metres,
    box,
    codes,
    facade,
    ledger,
    marks,
    only,
    page_scale,
    part,
    template,
    yard,
)
from tests.test_cad_underground_api import (
    CONTOUR,
    EDGE,
    Underground,
    site,  # noqa: F401
)
from tests.test_cad_underground_places import BOTH, joined, on_second
from tests.test_vor_fill_underground import _area, _fill, _rows

SLAB = {"kind": "slab"}
NO_WALL = {"kind": "wall", "location": "facade", "absent": True}
NO_EDGE = {"kind": "edge", "absent": True}
RING: list[Metres] = [*box(10, 10, 40, 30), (10.0, 10.0)]
# Стена и край - по трём сторонам плиты, нижняя (30 м) пуста.
OPEN: list[Metres] = [(10.0, 30.0), (10.0, 10.0), (40.0, 10.0), (40.0, 30.0)]
BOTTOM: list[Metres] = [(40.0, 30.0), (10.0, 30.0)]


def nothing(params: dict[str, Any], points: Sequence[Metres], **extra: Any) -> UndergroundPart:
    return part(params, points, **({"template_id": None} | extra))


def around(*extra: UndergroundPart, wall: Any = OPEN, edge: Any = RING) -> CadUndergroundRead:
    return ledger(part(SLAB, box(10, 10, 40, 30)), part(EDGE, edge), part(facade(), wall), *extra)


# --------------------------------------------------------------------------- пропуски


def test_accepted_absence_closes_the_gap() -> None:
    assert codes(around()) == {"walls_gap"} and around().incomplete
    # Пока решение не принято, пропуск остаётся пропуском.
    waiting = around(nothing(NO_WALL, BOTTOM, decision=None))
    assert codes(waiting) == {"walls_gap", "unreviewed"} and waiting.incomplete
    dropped = around(nothing(NO_WALL, BOTTOM, decision="excluded"))
    assert codes(dropped) == {"walls_gap"}

    place = nothing(NO_WALL, BOTTOM)
    done = around(place)
    (warning,) = done.warnings
    assert warning.code == "parts_absent" and warning.code not in INCOMPLETE
    assert warning.part_ids == [place.id] and warning.value_m == pytest.approx(30)
    assert not done.incomplete


def test_absence_closes_only_its_own_kind() -> None:
    walls = around(nothing(NO_EDGE, BOTTOM))
    assert codes(walls) >= {"walls_gap"}
    edges = around(nothing(NO_WALL, BOTTOM), wall=OPEN, edge=OPEN)
    assert codes(edges) == {"edges_gap", "parts_absent"}
    both = around(nothing(NO_WALL, BOTTOM), nothing(NO_EDGE, BOTTOM), edge=OPEN)
    assert not both.incomplete
    (warning,) = both.warnings
    assert warning.value_m == pytest.approx(60) and len(warning.part_ids) == 2


def test_waiting_absence_on_a_loose_sheet_does_not_hide_the_gap() -> None:
    place = nothing(NO_WALL, BOTTOM, sheet=OTHER, scale=SCALE, decision=None)
    found = ledger(part(SLAB, box(10, 10, 40, 30)), place, scales={SHEET: SCALE, OTHER: SCALE})
    assert "walls_gap" in codes(found) and "sheets_not_linked" not in codes(found)


def test_absence_is_not_a_wall_under_the_yard() -> None:
    """Стена двора на листе без связи со стенами остаётся непроверенной."""
    scales = {SHEET: SCALE, OTHER: SCALE}
    line = [(60.0, 60.0), (80.0, 60.0)]
    parts = (part(facade(), OPEN), part(yard(), line, sheet=OTHER))
    assert "sheets_not_linked" in codes(ledger(*parts, scales=scales))
    empty = nothing(NO_WALL, [(60.0, 80.0), (80.0, 80.0)], sheet=OTHER)
    assert "sheets_not_linked" in codes(ledger(*parts, empty, scales=scales))


def test_absence_closes_exactly_its_own_length() -> None:
    # Пропуск 4,4 м; у концов стена «дотягивается» на 0,3 м.
    wall = [(35.4, 30.0), (40.0, 30.0), (40.0, 10.0), (10.0, 10.0), (10.0, 30.0), (31.0, 30.0)]

    def left(*line: Metres) -> float | None:
        found = {
            item.code: item.value_m for item in around(nothing(NO_WALL, line), wall=wall).warnings
        }
        return found.get("walls_gap")

    assert left((33.15, 30), (33.25, 30)) == pytest.approx(3.7)
    # Остаток с одной стороны: 0,7 м - пропуск, 0,6 м - неточность обводки.
    assert left((32.0, 30), (35.4, 30)) == pytest.approx(0.7)
    assert left((31.9, 30), (35.4, 30)) is None


def test_absence_of_one_slab_does_not_close_the_other_across_the_seam() -> None:
    left = [(40.0, 30.0), (10.0, 30.0), (10.0, 10.0), (40.0, 10.0)]
    right = [(41.5, 10.0), (70.0, 10.0), (70.0, 30.0), (41.5, 30.0)]
    sheet = ledger(
        part(SLAB, box(10, 10, 40, 30)),
        part(EDGE, RING),
        part(facade(), left),
        part(SLAB, box(41.5, 10, 70, 30)),
        part(EDGE, [*box(41.5, 10, 70, 30), (41.5, 10.0)]),
        part(facade(), right),
        nothing(NO_WALL, [(40, 10), (40, 30)]),
    )
    found = {item.code: item.value_m for item in sheet.warnings}
    assert found["walls_gap"] == pytest.approx(20) and sheet.incomplete


# --------------------------------------------------------------------------- величины


@pytest.mark.parametrize("params", [NO_WALL, NO_WALL | {"location": "yard"}, NO_EDGE])
def test_length_is_known_and_the_area_is_exactly_zero(params: dict[str, Any]) -> None:
    found = only(nothing(params, BOTTOM))
    assert found.length_m == pytest.approx(30) and found.area_m2 == 0
    assert found.reasons == [] and not found.counted and found.height_mean_m is None


def test_source_and_scale_are_still_needed() -> None:
    assert only(nothing(NO_WALL, BOTTOM, source_note="")).reasons == ["source_missing"]
    blind = {SHEET: PageScale(SCALE.geometry, None)}
    without = only(nothing(NO_WALL, BOTTOM), scales=blind)
    assert without.reasons == ["calibration_missing"] and without.area_m2 is None
    moved = ledger(nothing(NO_WALL, BOTTOM), scales={SHEET: page_scale()})
    assert moved.parts[0].reasons == ["calibration_changed"] and moved.incomplete


def test_joint_cuts_the_length() -> None:
    found = only(nothing(NO_EDGE, [(10, 10), (60, 10)]), of=joined(), scales=BOTH)
    assert found.length_m == pytest.approx(30) and found.cut_m == pytest.approx(20)
    beyond = only(nothing(NO_EDGE, [(45, 10), (60, 10)]), of=joined(), scales=BOTH)
    assert beyond.reasons == ["outside_joint"] and beyond.area_m2 is None


def test_absence_does_not_continue_a_wall_beyond_the_joint() -> None:
    wall = part(EDGE, [(10, 10), (60, 10)])
    line: list[Metres] = [(40, 10), (60, 10)]
    whole = ledger(wall, on_second(EDGE, line), of=joined(), scales=BOTH)
    assert "joint_cut_lost" not in codes(whole)
    broken = ledger(wall, on_second(NO_EDGE, line, template_id=None), of=joined(), scales=BOTH)
    (lost,) = [item for item in broken.warnings if item.code == "joint_cut_lost"]
    assert lost.value_m == pytest.approx(20, abs=0.7)


def test_absence_is_in_no_sum_and_no_row() -> None:
    parts = [
        nothing(NO_WALL, BOTTOM),
        nothing(NO_EDGE, BOTTOM),
        nothing(NO_EDGE, [(50, 50), (60, 50)], decision=None),
    ]
    alone = ledger(*parts)
    assert alone.totals.by_kind == [] and alone.totals.accepted is None
    assert alone.totals.unreviewed is None and alone.totals.left_out == 0
    assert "no_template" not in codes(alone)
    assert underground_rows(alone, [template()]) == []

    whole, plain = around(parts[0]), around()
    assert whole.totals == plain.totals
    rows = underground_rows(whole, [template()])
    assert [row.kind for row in rows] == ["slab", "edge", "wall"]
    assert all(row.area_m2 > 0 and not row.incomplete for row in rows)
    assert not any(parts[0].id in row.part_ids for row in rows)


# --------------------------------------------------------------------------- противоречия


@pytest.mark.parametrize(
    ("empty", "real"),
    [
        (NO_WALL, facade()),
        # У места без стены высот нет: «друг над другом» они не бывают.
        (NO_WALL, {"kind": "wall", "location": "yard", "top": marks((0, -500))}),
        (NO_EDGE, EDGE),
    ],
)
def test_absence_on_a_real_part_is_a_contradiction(
    empty: dict[str, Any], real: dict[str, Any]
) -> None:
    sheet = ledger(nothing(empty, BOTTOM), part(real, BOTTOM))
    first, second = sheet.parts
    assert first.reasons == second.reasons == ["parts_overlap"]
    assert first.overlaps_with == [second.id] and not second.counted
    assert "parts_overlap" in codes(sheet) and sheet.incomplete


@pytest.mark.parametrize("decision", ["accepted", None])
@pytest.mark.parametrize(
    ("empty", "real", "aside"), [(NO_WALL, facade(), 1.5), (NO_EDGE, EDGE, 0.4)]
)
def test_absence_and_a_part_for_one_piece_of_the_contour(
    empty: dict[str, Any], real: dict[str, Any], aside: float, decision: str | None
) -> None:
    """Линии не совпадают, но закрывают один кусок контура: стена отступила внутрь плиты."""
    place = nothing(empty, BOTTOM)
    other = part(real, [(40, 30 - aside), (10, 30 - aside)], decision=decision)
    sheet = around(
        place,
        other,
        wall=OPEN if empty is NO_WALL else RING,
        edge=RING if empty is NO_WALL else OPEN,
    )
    (warning,) = [item for item in sheet.warnings if item.code == "absent_conflict"]
    assert set(warning.part_ids) == {place.id, other.id}
    assert warning.value_m == pytest.approx(30, abs=0.7)
    assert warning.code in INCOMPLETE and sheet.incomplete
    # Площадь принятой части верна: из итога она не выбывает.
    assert "parts_overlap" not in codes(sheet)
    assert sheet.parts[-1].counted is (decision == "accepted")


def test_neighbours_and_equal_lines_are_not_a_conflict() -> None:
    # Касание у углов короче 0,65 м; совпавшие линии уже названы повтором.
    assert "absent_conflict" not in codes(around(nothing(NO_WALL, BOTTOM)))
    same = around(nothing(NO_WALL, BOTTOM), wall=RING)
    assert "parts_overlap" in codes(same) and "absent_conflict" not in codes(same)
    waiting = nothing(NO_WALL, [(40, 30.4), (10, 30.4)], decision=None)
    assert "absent_conflict" not in codes(around(waiting, wall=RING))


# --------------------------------------------------------------------------- запись


def test_sizes_and_template_are_refused() -> None:
    def write(params: dict[str, Any], **extra: Any) -> CadUndergroundPartWrite:
        drawn = {
            "sheet": {"revision_id": str(SHEET[0]), "page_index": 0},
            "points": CONTOUR[:2],
        }
        return CadUndergroundPartWrite.model_validate(
            {"seen_sha256": "a", "name": "Участок", "params": params} | drawn | extra
        )

    write(NO_WALL)
    write(NO_EDGE)
    # Старая часть без признака - обычная.
    assert write(EDGE).params.model_dump()["absent"] is False
    for bad in (
        NO_WALL | {"ground": marks((0, 1))},
        NO_WALL | {"location": "yard", "top": marks((0, 1))},
        NO_WALL | {"bottom_mm": 0},
        NO_EDGE | {"height_mm": 100},
        yard(absent=True),
        {"kind": "step", "absent": True},
    ):
        with pytest.raises(ValidationError):
            write(bad)
    for params in (NO_WALL, NO_EDGE):
        with pytest.raises(ValidationError, match="Состав"):
            write(params, template_id=str(SHEET[0]))
        with pytest.raises(ValidationError, match="не допущение"):
            write(params, assumption=True)


async def test_ordinary_parts_are_stored_without_the_key(site: Underground) -> None:  # noqa: F811
    """Прежняя версия портала лишних ключей не принимает: откат не должен закрыть ведомость."""
    for params in (facade(), EDGE, NO_WALL, NO_EDGE):
        added = await site.add(params, CONTOUR[:2])
        assert added["params"]["absent"] is ("absent" in params)
    stored = [row.params for row in await site.rows()]
    assert sorted((row["kind"], row.get("absent")) for row in stored if "absent" in row) == [
        ("edge", True),
        ("wall", True),
    ]
    assert len(stored) == 4
    # Замена на обычную стену ключ убирает.
    empty = next(item for item in (await site.read())["parts"] if item["params"].get("absent"))
    back = await site.send("put", f"parts/{empty['id']}", site.body(facade(), CONTOUR[:2]))
    assert back.status_code == 200, back.text
    assert sum("absent" in row.params for row in await site.rows()) == 1


async def test_absence_completes_the_object_and_stays_out_of_the_vor(
    site: Underground,  # noqa: F811
) -> None:
    state = await site.template()
    values = {"zero_abs_mm": 100_000, "raise_mm": 300, "slab_top_mm": -4000}
    assert (await site.send("put", "settings", values)).status_code == 200
    await site.add(SLAB, template_id=state)
    await site.add(EDGE, [*CONTOUR, CONTOUR[0]], template_id=state)
    await site.add(facade(), CONTOUR, template_id=state)
    refused = await site.send("post", "parts", site.body(NO_WALL, template_id=state))
    assert refused.status_code == 422 and "Состав не задаётся" in refused.text

    place = await site.add(NO_WALL, [CONTOUR[3], CONTOUR[0]], decision=None)
    assert (await site.read())["incomplete"]
    before = _rows(await _fill(site))
    assert all(row["incomplete"] for row in before)

    body = {"part_ids": [place["id"]], "decision": "accepted"}
    accepted = await site.send("put", "parts/decisions", body)
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["incomplete"] is False
    assert accepted.json()["parts"][-1]["params"]["absent"] is True

    filled = await _fill(site)
    rows = _rows(filled)
    assert len(rows) == 3 and not any(row["incomplete"] for row in rows)
    # Количества прежние, строки с нулём нет.
    assert [_area(row) for row in rows] == [_area(row) for row in before]
    assert all(_area(row) > 0 for row in rows)
    (text,) = [item for item in filled["warnings"] if item.startswith("Подземная")]
    assert "по проекту нет" in text and "частей: 1" in text and " м)" in text
