"""Ручная очередь проёмов и полная диагностика лестниц на синтетическом плане."""

import hashlib
import json
from typing import Literal
from unittest.mock import MagicMock
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.cad_worker import monolith_handler
from app.contracts.cad_monolith import MonolithDiagnosticsFile, MonolithOpeningReview
from app.models.cad_monolith import CadMonolithSheet
from app.services import cad_monolith, cad_stairs
from app.services.cad_monolith_regions import check_plan_masks, is_recomputed_note
from tests.conftest import FakeObjectStorage
from tests.test_cad_fresh_masks import _document, _stair_page

_NOTE = "Проверьте возможные проёмы: показаны отдельно, из плиты не вычтены"


def _review(kind: Literal["stairs", "symbol", "partial"], top: int = 20) -> MonolithOpeningReview:
    # Те же поперечные границы, что у пары из _stair_page.
    return MonolithOpeningReview(
        kind=kind,
        ring_pt=[(50, top), (77, top), (77, 60), (50, 60), (50, top)],
        strong_sides=0 if kind == "stairs" else 2,
        witnesses=2,
    )


def test_paired_stair_stays_in_diagnostics_for_validation_and_3d() -> None:
    page = _stair_page()
    diag = page.diagnostics
    original = page.model_copy(deep=True)
    original.diagnostics = MonolithDiagnosticsFile(page_size_pt=diag.page_size_pt)
    before = page.model_dump_json(by_alias=True)

    assert cad_stairs.unpaired_opening_reviews(diag) == []
    assert _NOTE not in check_plan_masks(page, None)[1]
    assert page.model_dump_json(by_alias=True) == before
    monolith_handler._check_line_view(page, original)
    assert cad_stairs._bound_pairs(page) == diag.stair_pairs


@pytest.mark.parametrize("reason", ["hold", "no_pair", "wrong_span", "on_edge", "reused"])
def test_unconfirmed_stair_stays_in_queue(reason: str) -> None:
    page = _stair_page()
    diag = page.diagnostics
    zone = diag.opening_reviews[0]
    pair = diag.stair_pairs[0]
    if reason == "hold":
        zone.stair_hold = "count"
    elif reason == "no_pair":
        diag.stair_pairs.clear()
    elif reason == "wrong_span":
        pair.lower_span_pt = (51, 62)
    elif reason == "on_edge":
        zone.ring_pt = _review("stairs", top=45).ring_pt
    else:
        diag.stair_pairs.append(pair.model_copy())

    assert cad_stairs.unpaired_opening_reviews(diag) == [zone]
    assert _NOTE in check_plan_masks(page, None)[1]


@pytest.mark.parametrize("held", [False, True])
def test_two_matching_zones_are_ambiguous_even_if_one_is_held(held: bool) -> None:
    diag = _stair_page().diagnostics
    other = _review("stairs")
    if held:
        other.stair_hold = "pitch"
    diag.opening_reviews.append(other)
    assert cad_stairs.unpaired_opening_reviews(diag) == [diag.opening_reviews[0], other]


@pytest.mark.parametrize("transpose", [False, True])
def test_only_matched_stairs_are_removed_in_either_direction(transpose: bool) -> None:
    diag = _stair_page().diagnostics
    symbol = _review("symbol")
    partial = _review("partial", top=25)
    orphan = _review("stairs", top=50)
    diag.opening_reviews = [symbol, *diag.opening_reviews, orphan, partial]
    if transpose:
        diag.stair_pairs[0].axis = 0
        for zone in diag.opening_reviews:
            zone.ring_pt = [(y, x) for x, y in zone.ring_pt]
    assert cad_stairs.unpaired_opening_reviews(diag) == [symbol, orphan, partial]


def test_opening_note_is_recomputed_unless_annotated() -> None:
    assert is_recomputed_note(_NOTE)
    assert not is_recomputed_note(f"{_NOTE}. Сверить с разрезом")


@pytest.mark.parametrize("case", ["paired", "mixed", "held"])
async def test_publish_only_unpaired_openings(fake_storage: FakeObjectStorage, case: str) -> None:
    page = _stair_page()
    expected: list[MonolithOpeningReview] = []
    if case == "mixed":
        expected = [_review("symbol")]
        page.diagnostics.opening_reviews.extend(expected)
    elif case == "held":
        page.diagnostics.stair_pairs.clear()
        zone = page.diagnostics.opening_reviews[0]
        zone.stair_hold = "count"
        expected = [zone]
    doc = _document(page)
    before = doc.model_dump_json(by_alias=True)
    _, notes = check_plan_masks(page, None)
    assert (_NOTE in notes) == bool(expected)

    session = MagicMock(spec=AsyncSession)
    session.scalars.return_value = MagicMock()
    session.scalars.return_value.one_or_none.return_value = None
    protection = cad_monolith.MaskProtection({}, set())
    await cad_monolith.publish_pages(
        session,
        fake_storage,
        workspace_id=uuid4(),
        project_id=uuid4(),
        revision_id=uuid4(),
        job_id=uuid4(),
        attempt=1,
        document=doc,
        protected_masks=protection,
        force_needs_review={page.page},
    )
    assert doc.model_dump_json(by_alias=True) == before
    session.add.assert_called_once()
    (row,) = session.add.call_args.args
    assert isinstance(row, CadMonolithSheet)
    assert row.mask_status == "needs_review"
    overlays = [
        data for key, data in fake_storage.objects.items() if key.endswith(".openings.json")
    ]
    if expected:
        assert row.counts["shaft_review"] == 1
        (raw,) = overlays
        assert json.loads(raw) == [item.model_dump(mode="json") for item in expected]
        assert protection.openings == {"1": hashlib.sha256(raw).hexdigest()}
    else:
        assert "shaft_review" not in row.counts
        assert not overlays
        assert not protection.openings
