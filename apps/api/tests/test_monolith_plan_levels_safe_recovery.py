"""Толщина плиты по собственной подписи, общей заливке и косвенным подсказкам."""

from __future__ import annotations

import sys
from importlib import import_module
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import NamedTuple
from unittest.mock import patch

import pytest

type Row = dict[str, object]

_EMPTY: Row = {"mm": None, "top_mm": None, "reason": "no_label"}
_LABEL: Row = {
    "mm": 220,
    "top_mm": 3600,
    "source": "label",
    "label_pt": [20, 40, 70, 50],
    "labels_mm": [220],
}
_TITLE = "План плиты 1 этажа на отм. +3.600"
_OUTSIDE = SimpleNamespace(bounds=(200, 50, 230, 60))


class _Element(NamedTuple):
    id: str
    cls: str
    geom: object


@pytest.fixture(scope="module")
def levels() -> ModuleType:
    # Геометрия настоящая. Генератор CAD в окружение API не входит.
    pytest.importorskip("shapely")
    tools = Path(__file__).resolve().parents[3] / "tools" / "cad_engine"
    modules = {
        "pymupdf": SimpleNamespace(),
        "cad_monolith.elements": SimpleNamespace(El=_Element),
        "cad_monolith.plan_evidence": SimpleNamespace(
            Line=object, Tag=object, slab_tags=lambda *_: []
        ),
        "monolith_line_sheets": SimpleNamespace(
            depth_labels=lambda *_: [], slab_labels=lambda *_: []
        ),
    }
    with patch.object(sys, "path", [str(tools), *sys.path]), patch.dict(sys.modules, modules):
        sys.modules.pop("monolith_plan_levels", None)
        return import_module("monolith_plan_levels")


def _slab(key: str, left: int, right: int) -> Row:
    ring = [[left, 0], [right, 0], [right, 100], [left, 100], [left, 0]]
    return {"id": key, "class": "slab", "polygons_pt": [[ring]], "details": {}}


def _plates(
    levels: ModuleType,
    rows: dict[str, Row],
    *,
    title: str = _TITLE,
    lines: tuple[SimpleNamespace, ...] = (),
    proof: Row | None = None,
) -> dict[str, Row]:
    elements = [_slab("main", 0, 100)]
    if "side" in rows:
        elements.append(_slab("side", 110, 150))
    record = {"diagnostics": {"plates": rows, "plan_evidence": proof}}
    head = levels.Heading(title, (0, 0, 100, 10))
    page = SimpleNamespace(rect=SimpleNamespace(width=300, height=200))
    plates: dict[str, Row] = levels._view(page, lines, record, None, elements, [head])["plates"]
    return plates


def test_same_fill_keeps_edge_status_and_local_evidence(levels: ModuleType) -> None:
    rows = {
        "signed": _LABEL.copy(),
        "open": _EMPTY | {"confirmed": False, "candidate_mm": 220, "zones": [], "unresolved": []},
        "closed": _EMPTY | {"confirmed": True},
        "unknown": _EMPTY.copy(),
    }
    elements = [{"id": key, "details": {"fill": 1}} for key in rows]
    levels._share_fill(rows, elements)
    shared = _LABEL | {"source": "same_fill", "labels_mm": []}
    assert rows["open"] == shared | {
        "confirmed": False,
        "candidate_mm": 220,
        "zones": [],
        "unresolved": [],
    }
    assert rows["closed"] == shared | {"confirmed": True}
    assert rows["unknown"] == shared


@pytest.mark.parametrize("conflict", [{"zones": [1]}, {"unresolved": [2]}, {"candidate_mm": 240}])
def test_same_fill_does_not_hide_conflicts(levels: ModuleType, conflict: Row) -> None:
    rows = {"signed": _LABEL.copy(), "other": _EMPTY | conflict}
    elements = [{"id": key, "details": {"fill": 1}} for key in rows]
    levels._share_fill(rows, elements)
    assert rows["other"] == _EMPTY | conflict


@pytest.mark.parametrize(
    "evidence",
    [{"reason": "labels_conflict"}, {"reason": "covered_opening"}, {"candidate_mm": 240}],
)
def test_nearby_depth_keeps_main_refusal_or_candidate(levels: ModuleType, evidence: Row) -> None:
    with patch.object(levels, "depth_labels", return_value=[(_OUTSIDE, 220, 3600)]):
        rows = _plates(levels, {"main": _EMPTY | evidence})
    assert rows["main"] == _EMPTY | evidence


@pytest.mark.parametrize(("candidate", "expected"), [(240, 240), (None, 220)])
def test_main_only_suggests_a_missing_side_candidate(
    levels: ModuleType, candidate: int | None, expected: int
) -> None:
    side = _EMPTY | {"candidate_mm": candidate}
    rows = _plates(levels, {"main": _LABEL.copy(), "side": side})
    assert rows["side"] == _EMPTY | {"candidate_mm": expected}


def test_recovery_only_updates_clean_plates_in_a_mixed_view(levels: ModuleType) -> None:
    main = _EMPTY | {"zones": [1]}
    label = _LABEL | {"top_mm": None, "label_pt": [115, 40, 145, 50]}
    with patch.object(levels, "_printed", return_value={"main": _LABEL, "side": label}) as read:
        rows = _plates(levels, {"main": main, "side": _EMPTY.copy()})
    read.assert_called_once()
    assert rows == {"main": main, "side": label}


def test_recovery_accepts_missing_thickness_and_top_keys(levels: ModuleType) -> None:
    with patch.object(levels, "_printed", return_value={"main": _LABEL}):
        rows = _plates(levels, {"main": {"reason": "no_label"}})
    assert rows["main"] == {key: value for key, value in _LABEL.items() if key != "top_mm"}


def test_own_label_needs_one_owner_even_when_only_one_plate_can_recover(levels: ModuleType) -> None:
    pdf = pytest.importorskip("pymupdf")
    tag = SimpleNamespace(
        label=SimpleNamespace(bounds=_LABEL["label_pt"]),
        thickness_mm=220,
        top=SimpleNamespace(z_mm=3600),
    )
    main = _EMPTY | {"confirmed": False, "top_mm": 3600, "candidate_mm": 220, "labels_mm": []}
    evidence = {"main": main, "side": {"mm": 240, "top_mm": 3600}}
    record = {"diagnostics": {"plates": evidence}}
    head = levels.Heading(_TITLE, (0, 0, 100, 10))
    with (
        patch.object(levels, "pymupdf", pdf),
        patch.object(levels, "slab_tags", return_value=[tag]),
        pdf.open() as doc,
    ):
        page = doc.new_page()
        elements = [_slab("main", 0, 100), _slab("side", 110, 150)]
        view = levels._view(page, [], record, None, elements, [head])
        assert view["plates"]["main"] == _LABEL | {"confirmed": False, "candidate_mm": 220}
        assert main["mm"] is None
        elements[1] = _slab("side", 30, 80)
        view = levels._view(page, [], record, None, elements, [head])
        assert view["plates"]["main"] == main


@pytest.mark.parametrize(
    "blocked",
    [
        {"zones": [1]},
        {"unresolved": [2]},
        {"labels_mm": [240]},
        {"reason": "labels_conflict"},
        {"mm": 240},
    ],
)
def test_only_clean_rows_trigger_a_second_read(levels: ModuleType, blocked: Row) -> None:
    with patch.object(levels, "_printed", return_value={"main": _LABEL}) as read:
        rows = _plates(levels, {"main": _EMPTY | blocked})
    read.assert_not_called()
    assert rows["main"] == _EMPTY | blocked


@pytest.mark.parametrize(
    ("existing", "printed"),
    [
        ({"candidate_mm": 240}, {}),
        ({"top_mm": 3700}, {}),
        ({}, {"source": "same_fill"}),
        ({}, {"mm": 0}),
        ({}, {"mm": True}),
        ({}, {"mm": 220.0}),
        ({}, {"label_pt": None}),
        ({}, {"top_mm": None, "tops_seen": [3600, 3700]}),
    ],
)
def test_recovery_requires_a_consistent_own_label(
    levels: ModuleType, existing: Row, printed: Row
) -> None:
    with patch.object(levels, "_printed", return_value={"main": _LABEL | printed}):
        rows = _plates(levels, {"main": _EMPTY | existing})
    assert rows["main"] == _EMPTY | existing


@pytest.mark.parametrize("origin", ["depth_label", "auto_stack", "section"])
def test_indirect_thickness_stays_a_candidate(levels: ModuleType, origin: str) -> None:
    title = _TITLE
    proof: Row | None = None
    lines: tuple[SimpleNamespace, ...] = ()
    top: int | None = 3600
    if origin == "auto_stack":
        title = "План плиты 1-2 этажей на отм. +3.600, +7.200"
        lines = (
            SimpleNamespace(bounds=(200, 36, 230, 46), z_mm=3600),
            SimpleNamespace(bounds=(200, 22, 230, 32), z_mm=7200),
        )
        top = None
    if origin == "section":
        proof = {"source": "section", "floors": [1], "tops_mm": {"1": 3600}, "thickness_mm": [220]}
    main = _EMPTY | {"candidate_mm": 220 if proof else None}
    depths = [] if proof else [(_OUTSIDE, 220, top)]
    with patch.object(levels, "depth_labels", return_value=depths):
        rows = _plates(levels, {"main": main}, title=title, lines=lines, proof=proof)
    assert rows["main"] == _EMPTY | {"candidate_mm": 220}
