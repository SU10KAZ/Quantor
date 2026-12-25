"""Независимость контроля КР. PYTHONPATH: tools/cad_engine и генератор cad_monolith."""

import json
from pathlib import Path

import monolith_axis_scale as engine
import pymupdf
import pytest
from cad_monolith import axes, line_plans
from cad_monolith.dimension_ticks import Control
from cad_monolith.params import load_params
from monolith_view_masks import MarkGrid, ScaleError, fit

S = 6000 * 72 / 2540
AXES = [0.0, S, 2 * S]


def chain(track: float, mm: int) -> list[tuple[float, float, int]]:
    return [(t, track, mm) for t in (S / 2, 1.5 * S)] + [
        (track, t, mm) for t in (S / 2, 1.5 * S)
    ]


@pytest.mark.parametrize("rotation", [0, 90])
def test_diagonal_words_do_not_vote_twice(rotation: int) -> None:
    labels = [(t, t, 6000) for t in (S / 2, 1.5 * S)]
    with pytest.raises(ScaleError, match="no_span_candidates"):
        fit(AXES, AXES, rotation, labels, [], [])


@pytest.mark.parametrize("printed", [[], [100], [100, 200]])
@pytest.mark.parametrize("rotation", [0, 90])
def test_equal_parallel_solutions_not_resolved_by_print(
    printed: list[int], rotation: int
) -> None:
    labels = chain(-20, 12000) + chain(-10, 6000)
    with pytest.raises(ScaleError, match="ambiguous_scale"):
        fit(AXES, AXES, rotation, labels, printed, [])
    result = engine.fit_axis_grid_scale(
        digits_coords=AXES,
        letters_coords=AXES,
        rotation_deg=rotation,
        numeric_labels=labels[::-1],
        printed_denominators=printed,
    )
    assert not result["confirmed"]
    assert "mm_per_pdf_point_fitted" not in result
    for axis in ("X", "Y"):
        assert result["alternatives"][axis] == pytest.approx([6000 / S, 12000 / S])


def test_cross_validation_keeps_tracks_and_rejects_outlier() -> None:
    labels = chain(-10, 6000) + [(S / 2 + 1, -11, 6000), (S / 2, -40, 12000)]
    result = engine.fit_axis_grid_scale(
        digits_coords=AXES,
        letters_coords=AXES,
        rotation_deg=0,
        numeric_labels=labels,
        view="4",
        grid="A",
    )
    assert result["confirmed"] and result["fit_controls"] == 4
    records = result["observations"]
    assert len({r["text_id"] for r in records}) == len(records) == 5
    assert len({r["chain"] for r in records}) == 3
    for r in records:
        assert r["view"] == "4" and r["grid"] == "A" and r["source"] == "axis_grid"
        assert r["inlier"] == (r["value"] == 6000)
        assert r["residual_mm"] == pytest.approx(6000 - r["value"])
        assert (
            r["held_out_mm_per_pt"] == result["k_y" if r["direction"] == "X" else "k_x"]
        )


def test_held_out_error_is_not_global_median_error() -> None:
    labels = chain(-10, 6000)
    labels[0] = (S / 2, -10, 6024)
    labels[2:] = chain(-10, 5988)[2:]
    with pytest.raises(ScaleError, match="held_out_failure"):
        fit(AXES, AXES, 0, labels, [], [])


def test_stretched_scan_and_mixed_printed_scales() -> None:
    with pytest.raises(ScaleError, match="direction_mismatch"):
        fit(AXES, AXES, 0, chain(-10, 6000)[:2] + chain(-10, 6050)[2:], [], [])
    with pytest.raises(ScaleError, match="printed_scale_veto"):
        fit(AXES, AXES, 0, chain(-10, 6000), [100, 200], [])


def test_conflicting_ticks_even_without_consensus() -> None:
    labels = chain(-10, 6000) + [(S / 2, 20, 12000)]
    with pytest.raises(ScaleError, match="scale_conflict"):
        fit(AXES, AXES, 0, labels, [], [Control(False, 20, 0, S, 12000)])


@pytest.mark.parametrize("axis_k", [None, 6000 / S])
def test_linked_conflict_vetoes_eighty_percent_consensus(axis_k: float | None) -> None:
    ticks = [Control(v, 20, a, a + S, 6000) for v in (False, True) for a in AXES[:2]]
    ticks.append(Control(False, 50, 0, S, 12000))
    labels = chain(20, 6000) + [(S / 2, 50, 12000)]
    check = engine.check_ticks(ticks, labels, "1", "A", axis_k)
    assert check["reason"] == "scale_conflict" and not check["confirmed"]
    assert len(check["observations"]) == 5 and "mm_per_pdf_point_fitted" not in check


def test_shared_text_and_insufficient_controls() -> None:
    labels = chain(-10, 6000)
    with pytest.raises(ScaleError, match="insufficient_controls"):
        fit(AXES, AXES, 0, labels[1:3], [100], [])
    claimed: set[str] = set()
    fit(AXES, AXES, 0, labels, [], [], grid="A", claimed=claimed)
    with pytest.raises(ScaleError, match="shared_grid_dimensions"):
        fit(AXES, AXES, 0, labels, [], [], grid="B", claimed=claimed)


def test_independent_ticks_and_no_override_of_axis_tie() -> None:
    ticks = [Control(v, 20, a, a + S, 6000) for v in (False, True) for a in AXES[:2]]
    labels = chain(20, 6000)
    scale, _ = fit(AXES, AXES, 0, labels, [100], ticks)
    assert scale.source == "dimension_chains" and scale.mm_per_pt == pytest.approx(
        6000 / S
    )
    with pytest.raises(ScaleError):
        fit(AXES, AXES, 0, labels, [], ticks)
    with pytest.raises(ScaleError, match="ambiguous_scale"):
        fit(AXES, AXES, 0, labels + chain(-20, 6000) + chain(-40, 12000), [100], ticks)


def test_pdf_orientation_and_local_printed() -> None:
    with pymupdf.open() as pdf:
        page = pdf.new_page(width=800, height=500)
        page.insert_text((50, 50), "M 1:100")
        page.insert_text((500, 50), "M 1:200")
        page.insert_text((100, 100), "6000")
        page.insert_text((101, 100), "6000")
        page.insert_text((20, 250), "6000", rotate=90)
        page.set_rotation(90)
        assert engine.local_printed(page, (0, 0, 400, 500), load_params(None)) == [100]
        words = engine._extract_numeric_labels(page)
        assert [w.vertical for w in words] == [False, True]
        assert not engine.axis_pairs(
            [0, 240], [0, 200], [engine.Label(120, -5, 6000, True)]
        )


def test_pdf_scale_files_only_confirm_local_consensus(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    grid = axes.Axes(
        {1: 100, 2: 100 + S, 3: 100 + 2 * S},
        {"A": 100, "B": 100 + S, "C": 100 + 2 * S},
        [50],
        [50],
    )
    monkeypatch.setattr(line_plans, "is_line_plan", lambda page: False)
    monkeypatch.setattr(
        axes, "locate_plan", lambda page, params: (grid, (0, 0, 500, 500), {})
    )
    path = tmp_path / "synthetic.pdf"
    with pymupdf.open() as pdf:
        for conflict in (False, True):
            page = pdf.new_page(width=800, height=500)
            page.insert_text((100, 30), "M 1:100")
            page.insert_text((550, 30), "M 1:200")
            for mid in (100 + S / 2, 100 + 1.5 * S):
                page.insert_text((mid - 10, 60), "6000")
                page.insert_text((60, mid + 10), "6000", rotate=90)
                if conflict:
                    page.insert_text((mid - 10, 80), "12000")
                    page.insert_text((80, mid + 10), "12000", rotate=90)
        pdf.save(path)
    summary = engine.compute_scales_for_pdf(
        pdf_path=path, generators_root=tmp_path, out_dir=tmp_path
    )
    assert summary["confirmed_pages"] == [1]
    assert summary["unconfirmed"] == {"2": "ambiguous_scale"}
    assert not (tmp_path / "p0002_scale.json").exists()
    ok = json.loads((tmp_path / "p0001_scale.json").read_bytes())
    assert ok["printed_scale_labels"] == [100] and ok["fit_controls"] == 4
    diag = json.loads((tmp_path / "p0002_diagnostics.json").read_bytes())
    assert len(diag["alternatives"]["Y"]) == 2


@pytest.mark.parametrize("rotation", [0, 90])
def test_non_axis_ticks_do_not_corrupt_axis_fit_and_still_check_conflicts(
    rotation: int,
) -> None:
    # Локальный размер с засечками вне осей попадает в центр пролёта снаружи сетки,
    # но при верном масштабе он не должен срывать подтверждение по осям и засечкам.
    k = 6000 / S
    local_len_pt = 1500 / k
    mid = S / 2
    axis_labels = chain(-20, 6000)
    local_tick = Control(
        False, -10, mid - local_len_pt / 2, mid + local_len_pt / 2, 1500
    )
    local_label = (mid, -10, 1500)
    scale, _ = fit(
        AXES, AXES, rotation, [*axis_labels, local_label], [100], [local_tick]
    )
    assert scale.confirmed and scale.mm_per_pt == pytest.approx(k, rel=1e-4)

    # Конфликтующая засечка внутри сетки по-прежнему проверяется в check_ticks и вызывает scale_conflict.
    bad_tick = Control(False, S / 2, mid - local_len_pt, mid + local_len_pt, 1500)
    bad_label = (mid, S / 2, 1500)
    with pytest.raises(ScaleError, match="scale_conflict"):
        fit(AXES, AXES, rotation, [*axis_labels, bad_label], [100], [bad_tick])

    # Конкурирующая наружная подпись без засечек по-прежнему вызывает ambiguous_scale.
    with pytest.raises(ScaleError, match="ambiguous_scale"):
        fit(
            AXES,
            AXES,
            rotation,
            [*axis_labels, *chain(-10, 1500)],
            [100],
            [],
        )

    # Неоднозначная привязка (две подписи одного номинала у одной засечки) не снимает подпись с axis_fit.
    ambiguous_labels = [
        *axis_labels,
        (mid, -10, 1500),
        (mid + 0.5, -10, 1500),
        (1.5 * S, -10, 1500),
        (-10, mid, 1500),
        (-10, 1.5 * S, 1500),
    ]
    with pytest.raises(ScaleError, match="ambiguous_scale"):
        fit(AXES, AXES, rotation, ambiguous_labels, [100], [local_tick])


def test_local_printed_ignores_section_captions_but_keeps_mixed_plan_scales() -> None:
    rx = load_params(None).text("printed_scale_regex")

    def blk(text: str) -> dict[str, object]:
        return {
            "type": 0,
            "lines": [{"spans": [{"text": line}]} for line in text.splitlines()],
        }

    blocks_plan_and_section = [
        blk("М 1 : 100\nПлан плиты"),
        blk("М 1 : 50\nСечение 3.10-3.10"),
    ]
    assert engine._printed_from_blocks(blocks_plan_and_section, rx) == [100]

    blocks_mixed_plans = [
        blk("М 1 : 100"),
        blk("М 1 : 50\nПлан узла"),
    ]
    assert engine._printed_from_blocks(blocks_mixed_plans, rx) == [50, 100]

    # Фрагмент и ссылки внутри описания плиты не подавляются; «плана» и «схемы» тоже сохраняются.
    assert engine._printed_from_blocks(
        [blk("М 1 : 100\nПлан"), blk("М 1 : 50\nФрагмент 1")], rx
    ) == [50, 100]
    assert engine._printed_from_blocks(
        [blk("М 1 : 100\nПлан"), blk("М 1 : 50\nФундаментная плита (см. сечение 1-1)")],
        rx,
    ) == [50, 100]
    assert engine._printed_from_blocks(
        [blk("М 1 : 100\nПлан"), blk("М 1 : 50\nСечение 1-1\nФрагмент плана")], rx
    ) == [50, 100]
    # Подпись, разбитая на соседние блоки, и сечение как единственный вид окна.
    assert engine._printed_from_blocks([blk("М"), blk("1 : 100")], rx) == [100]
    assert engine._printed_from_blocks([blk("Сечение 1-1\nМ 1 : 100")], rx) == [100]


def _loose_grid() -> tuple[list[float], list[tuple[float, float, int]], MarkGrid]:
    """Семь осей через 6000 мм; у двух марок из трёх нет своей линии."""
    steps = [i * S for i in range(7)]
    labels = [(t + S / 2, -20.0, 6000) for t in steps[:-1]]
    labels += [(-20.0, t + S / 2, 6000) for t in steps[:-1]]
    lost = [t for i, t in enumerate(steps) if i % 3]
    return (
        steps[::3],
        labels,
        {
            "loose_marks": ["2п"],
            "loose_pt": [[t + 3, -40.0] for t in lost] + [[-40.0, t + 3] for t in lost],
        },
    )


def test_span_across_a_mark_without_a_line_is_not_a_control() -> None:
    axes, labels, loose = _loose_grid()
    # Без сведений о выброшенных марках ложный масштаб втрое мельче «подтверждён».
    scale, _ = fit(axes, axes, 0, labels, [], [])
    assert scale.mm_per_pt == pytest.approx(2000 / S, rel=1e-5)
    points = [(x, y) for x, y in loose["loose_pt"]]
    assert not engine.axis_pairs(axes, axes, engine.unique_labels(labels), points)
    with pytest.raises(ScaleError, match="loose_axis_marks"):
        fit(axes, axes, 0, labels, [], [], loose=loose)


def test_span_across_a_loose_mark_does_not_argue_with_ticks() -> None:
    axes = [0.0, S, 2 * S, 5 * S, 8 * S]
    labels = [((i + 0.5) * S, -20.0, 6000) for i in range(8)]
    labels += [(y, x, mm) for x, y, mm in labels]
    ticks = [
        Control(v, -20, i * S, (i + 1) * S, 6000)
        for v in (False, True)
        for i in range(2)
    ]
    loose: MarkGrid = {
        "loose_marks": ["4п"],
        "loose_pt": [[i * S, -40.0] for i in (3, 4, 6, 7)]
        + [[-40.0, i * S] for i in (3, 4, 6, 7)],
    }
    scale, _ = fit(axes, axes, 0, labels, [], ticks, loose=loose)
    assert scale.mm_per_pt == pytest.approx(6000 / S, rel=1e-5)
    # Ложные пролёты через марки спорили бы с верными, и лист пропал бы зря.
    with pytest.raises(ScaleError, match="ambiguous_scale"):
        fit(axes, axes, 0, labels, [], ticks)


def test_incomplete_mark_grid_needs_ticks() -> None:
    labels = chain(20, 6000) + chain(-10, 6000)
    ticks = [Control(v, 20, a, a + S, 6000) for v in (False, True) for a in AXES[:2]]
    # Место марки другого размера неизвестно: одних пролётов всё равно мало.
    loose: MarkGrid = {"loose_marks": ["7/А"]}
    with pytest.raises(ScaleError, match="loose_axis_marks"):
        fit(AXES, AXES, 0, labels, [], [], loose=loose)
    scale, _ = fit(AXES, AXES, 0, labels, [], ticks, loose=loose)
    assert scale.mm_per_pt == pytest.approx(6000 / S, rel=1e-5)


def test_bold_ticks_check_the_scale_but_do_not_give_it() -> None:
    ticks = [Control(v, 20, a, a + S, 6000) for v in (False, True) for a in AXES[:2]]
    labels = chain(20, 6000)
    assert fit(AXES, AXES, 0, labels, [100], ticks)[0].source == "dimension_chains"
    with pytest.raises(ScaleError, match="no_span_candidates"):
        fit(AXES, AXES, 0, labels, [100], ticks, check_only=True)
    # Противоречие осям жирные засечки по-прежнему ловят.
    wrong = [Control(False, 20, 0, 2 * S, 6000), *ticks[2:]]
    with pytest.raises(ScaleError, match="scale_conflict"):
        fit(
            AXES,
            AXES,
            0,
            [*chain(-10, 6000), (S, 20, 6000), *labels[2:]],
            [100],
            wrong,
            check_only=True,
        )


def test_equal_captions_of_parallel_chains_link_to_the_nearer_one() -> None:
    tick = Control(True, 100, 200, 300, 3650)

    def caption(x: float) -> engine.Label:
        return engine.Label(x, 250, 3650, True, 13)

    near, far = caption(93), caption(113)
    assert engine.own_label([far, near], tick) == near
    assert engine.own_label([near], tick) == near
    # Одинаково близкие подписи не разделить: связи нет, масштаб не подтверждается.
    assert engine.own_label([near, caption(108)], tick) is None
    assert engine.own_label([], tick) is None
