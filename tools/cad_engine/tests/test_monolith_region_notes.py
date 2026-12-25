"""Заметки листа по диагностике движка. PYTHONPATH дополнительно содержит apps/api."""

import pytest
from app.contracts.cad_monolith import MonolithPageFile
from app.services.cad_monolith_regions import (
    _VIEW_REASONS,
    RECOMPUTED_NOTE_PREFIXES,
    check_plan_masks,
)


def _page(**diagnostics: object) -> MonolithPageFile:
    return MonolithPageFile.model_validate(
        {
            "page": 7,
            "status": "ok",
            "sheet": {"kind": "vertical"},
            "diagnostics": diagnostics,
        }
    )


def _notes(**diagnostics: object) -> list[str]:
    plain = check_plan_masks(_page(), None)[1]
    return [
        n for n in check_plan_masks(_page(**diagnostics), None)[1] if n not in plain
    ]


def _view(**extra: object) -> dict[str, object]:
    axes = {"x_pt": {"1п": 1.0}, "y_pt": {"Ап": 1.0}, "rotation_deg": 0}
    return {
        "roi": 1,
        "bounds_norm": [0, 0, 1, 1],
        "axes": axes,
        "building_axes": {},
        **extra,
    }


@pytest.mark.parametrize(
    ("warning", "text"),
    [
        ("slab_holes_conflict", "Плита не построена"),
        ("mixed_hatch_step", "Редкая штриховка"),
    ],
)
def test_new_line_warnings_have_a_note(warning: str, text: str) -> None:
    assert [n for n in _notes(line_warning=warning) if n.startswith(text)]


def test_failed_capitals_are_visible() -> None:
    (note,) = _notes(view_profiles={"2": {"capital_note": "capital_geometry: h=450"}})
    assert note.startswith("Капители прочитаны не полностью: вид 7.2")


@pytest.mark.parametrize(
    "diagnostics",
    [{"mixed_hatch_step": True}, {"view_profiles": {"1": {"mixed_hatch_step": True}}}],
)
def test_two_hatch_steps_are_visible(diagnostics: dict[str, object]) -> None:
    (note,) = _notes(**diagnostics)
    assert note.startswith("Два шага штриховки")


def test_grid_doubts_are_visible_and_short() -> None:
    loose = [f"{i}п" for i in range(1, 41)]
    plain = _notes(region_candidates=[_view()])
    notes = _notes(
        region_candidates=[
            _view(
                mark_grid={"replaced": "unconfirmed_axes", "loose_marks": loose},
                marker_warnings=["1/А: повтор подписи"],
                multi_building=True,
            )
        ]
    )
    marks, repeats, buildings = [n for n in notes if n not in plain]
    assert marks == (
        "Марки осей без своей линии: вид 7.1: "
        + ", ".join(loose[:10])
        + " и ещё 30. В сетку не вошли"
    )
    assert repeats == "Проверьте марки осей: вид 7.1: 1/А: повтор подписи"
    assert buildings.startswith("На виде марки нескольких корпусов: вид 7.1")
    # Заметки считаются заново: при повторной публикации не удваиваются.
    assert all(
        n.startswith(RECOMPUTED_NOTE_PREFIXES) for n in (marks, repeats, buildings)
    )


def test_note_fields_do_not_change_the_saved_page() -> None:
    noted = _page(
        region_candidates=[
            _view(mark_grid={"loose_marks": ["1"]}, multi_building=True)
        ],
        view_profiles={"1": {"capital_note": "x"}},
        mixed_hatch_step=True,
    )
    assert (
        noted.model_dump_json() == _page(region_candidates=[_view()]).model_dump_json()
    )


def test_loose_marks_refusal_is_explained() -> None:
    notes = _notes(view_fallback="loose_axis_marks")
    assert any(_VIEW_REASONS["loose_axis_marks"] in n for n in notes)
