"""Один объект — один канал: доказанная пара маршей, вычтенный проём или ручная проверка.

Нужны PyMuPDF и Shapely из окружения CAD-движка; без них тесты пропускаются.
"""

from __future__ import annotations

import hashlib
import importlib
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from app.contracts.cad_monolith import MonolithOpeningReview

ENGINE = Path(__file__).resolve().parents[3] / "tools" / "cad_engine"

Shape = list[list[list[float]]]


def _rect(x: float, y: float, u: float, v: float) -> Shape:
    return [[[x, y], [u, y], [u, v], [x, v], [x, y]]]


@pytest.fixture
def reviews(monkeypatch: pytest.MonkeyPatch) -> ModuleType:
    pytest.importorskip("pymupdf")
    pytest.importorskip("shapely")
    monkeypatch.syspath_prepend(str(ENGINE))
    return importlib.import_module("monolith_opening_reviews")


@pytest.fixture
def page(reviews: ModuleType) -> Iterator[Any]:
    with reviews.pymupdf.open() as pdf:
        yield pdf.new_page(width=320, height=250)


def _draw_stairs(page: Any, *, arrows: bool) -> tuple[Shape, list[Shape], list[Shape], float]:
    """Два марша с разрывом в нижнем; без встречной стрелки подъём не доказан."""
    for y in range(60, 151, 10):
        page.draw_line((75, y), (115, y), width=1)
    for y in (60, 70, 80, 90, 130, 140, 150):
        page.draw_line((30, y), (70, y), width=1)
    page.draw_line((30, 25), (115, 25), width=1)
    page.draw_polyline([(47, 68), (50, 60), (53, 68)], width=0.25)
    if arrows:
        page.draw_polyline([(92, 142), (95, 150), (98, 142)], width=0.25)
    return _rect(0, 0, 210, 200), [], [_rect(75, 60, 115, 150)], 30


def _draw_signs(page: Any) -> tuple[Shape, list[Shape], list[Shape], float]:
    """Два вычтенных проёма-образца и два одинаковых знака, ещё не вычтенных из плиты."""
    slab = _rect(0, 0, 300, 160)
    for x in (10, 50, 90, 130):
        page.draw_polyline([(x, 30), (x + 4, 14), (x + 30, 10)], width=0.5)
        if x < 90:
            slab.extend(_rect(x, 10, x + 30, 30))
        else:
            page.draw_polyline(_rect(x, 10, x + 30, 30)[0], width=1)
    return slab, [], [], 35


def test_proven_pair_goes_to_exactly_one_channel(reviews: ModuleType, page: Any) -> None:
    args = _draw_stairs(page, arrows=True)
    pairs: list[Any] = []
    assert reviews.openings(page, *args, pairs, split_stairs=True) == []
    assert len(pairs) == 1

    # Без приёмника пар распознанная лестница не пропадает молча.
    (zone,) = reviews.openings(page, *args, split_stairs=True)
    assert zone["kind"] == "stairs"


def test_default_call_keeps_zone_that_binds_the_pair(reviews: ModuleType, page: Any) -> None:
    args = _draw_stairs(page, arrows=True)
    pairs: list[Any] = []
    (zone,) = reviews.openings(page, *args, pairs)
    assert zone["kind"] == "stairs" and "stair_hold" not in zone
    assert len(pairs) == 1


def test_conflicting_pair_stays_in_manual_review(reviews: ModuleType, page: Any) -> None:
    args = _draw_stairs(page, arrows=False)
    pairs: list[Any] = []
    (zone,) = reviews.openings(page, *args, pairs, split_stairs=True)
    assert zone["kind"] == "stairs" and zone["stair_hold"] == "arrows"
    assert not pairs


def test_only_applied_opening_leaves_manual_queue(reviews: ModuleType, page: Any) -> None:
    args = _draw_signs(page)
    before = reviews.openings(page, *args)
    assert [mark["kind"] for mark in before] == ["symbol", "symbol"]
    first, second = before

    assert reviews.openings(page, *args, applied_ids=[reviews.review_id(first)]) == [second]
    assert reviews.openings(page, *args, applied_ids=[]) == before
    assert reviews.openings(page, *args, applied_ids={"opening-review-unknown"}) == before


def test_review_id_matches_portal_mask_id(reviews: ModuleType, page: Any) -> None:
    """Формула `cad_monolith.read_sheet_masks`: ID из портала годится для `applied_ids`."""
    for mark in reviews.openings(page, *_draw_signs(page)):
        identity = MonolithOpeningReview.model_validate(mark).model_dump_json(
            exclude={"stair_hold"}
        )
        digest = hashlib.sha256(identity.encode()).hexdigest()
        assert reviews.review_id(mark) == f"opening-review-{digest[:16]}"
