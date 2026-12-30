"""Повторная проверка высоты КР оставляет решение за человеком."""

import sys
from importlib import import_module
from itertools import permutations
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from app.contracts.cad_monolith import (
    MonolithElementFile,
    MonolithPlanPlate,
    MonolithPlanUpright,
    MonolithPlanView,
)
from app.services.cad_sheet_axes import Seat


@pytest.fixture(scope="module")
def engine() -> ModuleType:
    # В окружении API нет Shapely и PyMuPDF. Проверяем решение после расчёта геометрии.
    tools = Path(__file__).resolve().parents[3] / "tools" / "cad_engine"
    modules = {
        "kr_height_recovery": SimpleNamespace(HeightIndex=object),
        "kr_ifc_audit_contacts": SimpleNamespace(Prism=object),
        "shapely": SimpleNamespace(Polygon=Mock(), MultiPolygon=tuple),
        "pymupdf": SimpleNamespace(),
    }
    with patch.object(sys, "path", [str(tools), *sys.path]), patch.dict(sys.modules, modules):
        sys.modules.pop("kr_recovery", None)
        return import_module("kr_recovery")


def _recover(
    engine: ModuleType,
    *,
    floors: tuple[int, int] = (1, 2),
    parts: list[MonolithPlanUpright] | None = None,
    tag: str | None = "2:s:2",
    neighbor_view: str = "2",
    height: int | None = 3000,
    candidate: int | None = None,
) -> dict[str, object]:
    if parts is None:
        part = MonolithPlanUpright(above="2", reason="above_thickness_unknown")
        parts = [part.model_copy(update={"candidate_mm": candidate})]
    lower = MonolithPlanView(floors=[floors[0]], tops_mm=[0], uprights={"w": parts})
    upper = MonolithPlanView(
        floors=[floors[1]],
        tops_mm=[3200],
        plates={"s": MonolithPlanPlate(mm=200, source="label")},
    )
    wall = MonolithElementFile(
        id="w",
        element_class="wall",
        polygons_pt=[[[[0, 0], [10, 0], [10, 1], [0, 1], [0, 0]]]],
    )
    views = {
        "1": SimpleNamespace(plan=lower, elements=[wall], scale=1),
        "2": SimpleNamespace(plan=upper, elements=[]),
    }
    seats = {"1": (Seat(0, (0, 0)),)}
    model = SimpleNamespace(
        source_sha256="a" * 64,
        views=[SimpleNamespace(view=key, frame="volume") for key in views],
    )
    book = engine.SectionBook(model.source_sha256, ())
    records = [
        {"gid": "a", "view": "2", "tag": "2:s:1"},
        {"gid": "b", "view": neighbor_view, "tag": tag},
    ]
    prisms = [SimpleNamespace(index=i, slab=True, top=3200) for i in range(2)]
    with (
        patch.object(engine, "_position", return_value=(views, seats)),
        patch.object(engine, "HeightIndex") as index,
    ):
        index.return_value.assess.return_value = {
            "status": "supported",
            "height_mm": height,
            "neighbors": [0, 1],
        }
        report = engine.recovery(model, None, records, prisms, book)
    assert report["mode"] == "review_only"
    rows: list[dict[str, object]] = report["uprights"]
    (row,) = rows
    return row


@pytest.mark.parametrize(
    ("floors", "candidate", "decision"),
    [
        ((-1, 1), None, "review_height"),
        ((-1, 0), 3000, "adjacency_unproved"),
        ((0, 1), 3000, "adjacency_unproved"),
        ((1, 3), 3000, "adjacency_unproved"),
        ((1, 2), 3000, "review_height"),
    ],
)
def test_adjacent_floors(
    engine: ModuleType, floors: tuple[int, int], candidate: int | None, decision: str
) -> None:
    row = _recover(engine, floors=floors, candidate=candidate)
    assert row["decision"] == decision
    if decision == "review_height":
        assert row["proposed_height_mm"] == 3000
    else:
        assert "proposed_height_mm" not in row


def test_only_unknown_parts_supply_reasons_in_any_order(engine: ModuleType) -> None:
    known = MonolithPlanUpright(share=0.5, height_mm=3000)
    first = MonolithPlanUpright(share=0.25, reason="above_thickness_unknown")
    second = MonolithPlanUpright(share=0.25, reason="missing_floor")
    for parts in permutations([known, first, second]):
        row = _recover(engine, parts=list(parts))
        assert row["decision"] == "complex_parts"
        assert row["source_reason"] == "above_thickness_unknown"
        assert row["unknown_reasons"] == ["above_thickness_unknown", "missing_floor"]
        assert "proposed_height_mm" not in row

    row = _recover(engine, parts=[known, second, second])
    assert row["decision"] == "complex_parts"
    assert row["source_reason"] == "missing_floor"


@pytest.mark.parametrize("tag", [None, "", "s", "s:1", ":s:2", "2::2", "2:s:", "3:s:2"])
def test_bad_slab_tag_blocks_proposal(engine: ModuleType, tag: str | None) -> None:
    row = _recover(engine, tag=tag)
    assert row["decision"] == "plate_not_confirmed"
    assert "proposed_height_mm" not in row


def test_all_neighbors_must_belong_to_target_view(engine: ModuleType) -> None:
    row = _recover(engine, neighbor_view="3")
    assert row["decision"] == "foreign_slab"
    assert "proposed_height_mm" not in row


@pytest.mark.parametrize(
    ("height", "candidate", "decision"),
    [
        (None, None, "invalid_height"),
        (0, None, "invalid_height"),
        (-1, None, "invalid_height"),
        (3000, 2999, "candidate_mismatch"),
        (3000, 0, "candidate_mismatch"),
    ],
)
def test_supported_geometry_still_requires_valid_height(
    engine: ModuleType, height: int | None, candidate: int | None, decision: str
) -> None:
    row = _recover(engine, height=height, candidate=candidate)
    assert row["decision"] == decision
    assert "proposed_height_mm" not in row
