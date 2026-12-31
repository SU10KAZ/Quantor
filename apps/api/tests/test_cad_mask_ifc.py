"""Черновик тома по маскам КР в тела для IFC: без базы и хранилища."""

from __future__ import annotations

import hashlib
import importlib.util
import io
import re
import uuid
from collections.abc import Sequence
from datetime import UTC, datetime
from typing import Any

import pytest

from app.contracts.cad_slab_preview import (
    CadSheetBeamRead,
    CadSheetBuildingRead,
    CadSheetOmittedRead,
    SheetFrame,
)
from app.services import cad_mask_ifc
from app.services.ifc_step import step_text
from app.services.model_ifc import ModelIfc, ModelSolid, Point, Ring, model_ifc, prepare_solid
from tests.test_cad_sheet_building import (
    SQUARE,
    Y_MARKS,
    _assemble,
    _axes,
    _element,
    _page,
    _plan,
)
from tests.test_cad_sheet_building_grid import RELEASE, _grid, _group

HOLE = [(112, 212), (114, 212), (114, 214), (112, 214), (112, 212)]
FRAMES: tuple[SheetFrame, ...] = ("building", "volume")
FAR = [(x + 40, y) for x, y in SQUARE]


def _plan_masks(model: CadSheetBuildingRead, frame: SheetFrame = "volume") -> cad_mask_ifc.MaskPlan:
    return cad_mask_ifc.plan_masks(model, frame)


def _mixed() -> CadSheetBuildingRead:
    """Лист 1 стоит на сетке здания, листу 2 её марок не хватило."""
    other = _axes({"11": 100.0, "12": 200.0, "13": 300.0}, {"Ш": 300.0, "Щ": 200.0})
    return _assemble(_page(1, axes=_axes()), _page(2, axes=other), grid=_grid(_group("1", 500_000)))


def _solids(plan: cad_mask_ifc.MaskPlan) -> list[ModelSolid]:
    return [s for b in plan.buildings for storey in b.storeys for s in storey.solids]


def _write(plan: cad_mask_ifc.MaskPlan, out: io.BytesIO | None = None) -> ModelIfc:
    return model_ifc(
        plan.buildings,
        io.BytesIO() if out is None else out,
        project_id=uuid.UUID(int=7),
        project_name="Объект",
        moment=datetime(2026, 12, 26, tzinfo=UTC),
    )


def _parts(key: str, cls: str, *rings: Sequence[tuple[float, float]]) -> dict[str, Any]:
    element = _element(key, cls)
    element["polygons_pt"] = [[[list(p) for p in ring] for ring in rings]]
    return element


def test_metres_become_millimetres_and_heights_follow_the_floor() -> None:
    plan = _plan_masks(_assemble(_page(1, axes=_axes())))
    slab, column = _solids(plan)
    assert slab.kind == "floor_slab" and (slab.z_bottom, slab.z_top) == (-200, 0)
    assert column.kind == "monolith_column" and (column.z_bottom, column.z_top) == (0, 3000)
    assert slab.shell[0] == pytest.approx((11000.0, -21000.0), abs=2)
    assert (slab.key, column.key) == ("1:s1:1", "1:v1:1")
    (building,) = plan.buildings
    assert building.label == "КР3 — предварительно, не принято"
    assert building.key.startswith("masks-") and not building.axes
    assert [(s.key, s.label, s.elevation_mm) for s in building.storeys] == [
        ("z0", "Этаж 1, +0,000", 0)
    ]
    assert (plan.views_total, plan.views_exported, plan.storeys, plan.frame) == (1, 1, 1, "volume")


def test_parts_and_holes_become_separate_solids() -> None:
    slab = _parts("s1", "slab", SQUARE, HOLE)
    slab["polygons_pt"].append([[list(p) for p in FAR]])
    plan = _plan_masks(_assemble(_page(1, axes=_axes(), elements=[slab])))
    first, second = _solids(plan)
    assert (first.key, second.key) == ("1:s1:1", "1:s1:2")
    assert len(first.holes) == 1 and not second.holes
    assert not _write(plan).skipped


SQUARE_MM: Ring = [(0, 0), (1000, 0), (1000, 1000), (0, 1000)]
SPIKE_MM: Ring = [(0, 0), (500, 0), (500, -1), (500, 0), *SQUARE_MM[1:]]


def _rect(x1: float, y1: float, x2: float, y2: float) -> Ring:
    return [(x1, y1), (x2, y1), (x2, y2), (x1, y2)]


@pytest.fixture
def without_shapely(monkeypatch: pytest.MonkeyPatch) -> None:
    def unavailable(name: str) -> None:
        assert name.startswith("shapely.")
        raise ImportError(name)

    monkeypatch.setattr(cad_mask_ifc, "import_module", unavailable)


def _metres(ring: Ring) -> list[Point]:
    return [(x / 1000, y / 1000) for x, y in ring]


def _slab_mm(outer: Ring, *holes: Ring) -> CadSheetBuildingRead:
    model = _assemble(_page(1, axes=_axes(), elements=[_element("s1", "slab")]))
    slab = model.floors[0].slabs[0]
    slab.holes = len(holes)
    model.shapes_m[slab.shape] = [[_metres(ring) for ring in (outer, *holes)]]
    return model


def _wall_and_beam_mm(outer: Ring) -> CadSheetBuildingRead:
    model = _assemble(_page(1, axes=_axes(), elements=[_element("v1", "wall")]))
    floor = model.floors[0]
    assert floor.verticals is not None
    model.verticals_m[floor.verticals][0].polygons_m = [[_metres(outer)]]
    floor.beams.append(
        CadSheetBeamRead(
            id="b1",
            polygons_m=[[_metres(outer)]],
            top_mm=0,
            bottom_mm=-400,
            width_mm=1000,
            height_mm=400,
            volume_m3=0.4,
            source="test",
        )
    )
    return model


def _net_mm2(solid: ModelSolid) -> float:
    def area(ring: Ring) -> float:
        return (
            abs(sum(ring[i - 1][0] * y - ring[i - 1][1] * x for i, (x, y) in enumerate(ring))) / 2
        )

    return area(solid.shell) - sum(area(hole) for hole in solid.holes)


def test_wall_and_beam_recover_one_mm_spike_without_area_loss() -> None:
    raw = ModelSolid("wall", "monolith_wall", SPIKE_MM, 0, 3000)
    with pytest.raises(ValueError, match="рёбра 1 и 2"):
        prepare_solid(raw, 0)
    plan = _plan_masks(_wall_and_beam_mm(SPIKE_MM))
    beam, wall = _solids(plan)
    assert not plan.skipped
    assert (beam.key, wall.key) == ("1:beam:b1:-400:0:1", "1:v1:1")
    for solid in (wall, beam):
        assert _net_mm2(solid) == _net_mm2(raw) == 1_000_000
        assert len(solid.shell) == 4
        prepare_solid(solid, 0)
    assert _write(plan).written == {"monolith_wall": 1, "beam": 1}


def test_slab_removes_spikes_in_both_rings_including_across_the_seam() -> None:
    hole = [(300, 199), (300, 200), (400, 200), (400, 400), (200, 400), (200, 200), (300, 200)]
    raw = ModelSolid("slab", "floor_slab", SPIKE_MM, -200, 0, holes=[hole])
    plan = _plan_masks(_slab_mm(SPIKE_MM, hole))
    (slab,) = _solids(plan)
    assert not plan.skipped and slab.key == "1:s1:1"
    assert len(slab.shell) == len(slab.holes[0]) == 4
    assert _net_mm2(slab) == _net_mm2(raw) == 960_000
    prepare_solid(slab, 0)


def test_spike_cleanup_rejects_excessive_area_change_from_rounding() -> None:
    # На длинной грани сдвиг на 0,4 мкм изменит площадь на 200 мм² при допуске 100 мм².
    ring = [(0, 0), (50, 0), (50, -1), (50, 0), (100.0004, 0), (100.0004, 500000), (0, 500000)]
    plan = _plan_masks(_slab_mm(ring))
    assert not plan.buildings
    (skipped,) = plan.skipped
    assert "рёбра 1 и 2" in skipped.reason


def test_touching_holes_and_edge_cut_split_slab_without_area_loss() -> None:
    pytest.importorskip("shapely")
    left = [(100, 100), (200, 100), (200, 200), (100, 200)]
    right = [(200, 100), (300, 100), (300, 200), (200, 200)]
    cut = [(400, 0), (500, 0), (500, 1000), (400, 1000)]
    model = _slab_mm(SQUARE_MM, left, right, cut)
    plan = _plan_masks(model)
    first, second = _solids(plan)
    assert not plan.skipped and first.key != second.key
    assert len(first.holes) == 1 and not second.holes
    assert _net_mm2(first) + _net_mm2(second) == 1_000_000 - 2 * 10_000 - 100_000
    for solid in (first, second):
        prepare_solid(solid, 0)
    assert _write(plan).written == {"floor_slab": 2}
    assert _plan_masks(model) == plan


def test_coordination_view_bytes_match_original_export() -> None:
    model = _slab_mm(SQUARE_MM, _rect(100, 100, 300, 300))
    model.revision_id = uuid.UUID(int=1)
    model.job_id = uuid.UUID(int=2)
    out = io.BytesIO()
    assert not _write(_plan_masks(model), out).skipped
    assert b"ViewDefinition [CoordinationView]" in out.getvalue()
    # SHA-256 синтетической выгрузки на 48d50ea4.
    expected = "d802b2df2df9e02430827beb5691ceb9608fb398070b7e8806d6c8e73088da45"
    assert hashlib.sha256(out.getvalue()).hexdigest() == expected


@pytest.mark.usefixtures("without_shapely")
@pytest.mark.parametrize(
    ("first", "second", "union"),
    [
        (_rect(100, 100, 200, 200), _rect(200, 100, 300, 200), 20_000),
        (_rect(100, 100, 200, 200), _rect(200, 150, 300, 250)[::-1], 20_000),
        (_rect(100, 100, 200, 200), _rect(200, 200, 300, 300), 20_000),
        (_rect(100, 100, 300, 300), _rect(200, 200, 400, 400), 70_000),
        (_rect(100, 100, 900, 900), _rect(100, 100, 900, 900)[::-1], 640_000),
        # Два пересечения на третях микрона.
        ([(100, 100), (400, 100), (100, 300)], _rect(200, 100, 300, 300), 40_000),
    ],
    ids=["edge", "partial_edge", "vertex", "overlap", "duplicate", "oblique"],
)
def test_exact_hole_union(first: Ring, second: Ring, union: int) -> None:
    model = _slab_mm(SQUARE_MM, first, second)
    plan = _plan_masks(model)
    (slab,) = _solids(plan)
    assert not plan.skipped and len(slab.holes) == 1
    assert _net_mm2(slab) == 1_000_000 - union
    prepare_solid(slab, 0)
    assert _write(plan).written == {"floor_slab": 1}
    assert _plan_masks(model) == plan


@pytest.mark.usefixtures("without_shapely")
def test_cluster_covers_a_nested_hole_and_reaches_slab_edge() -> None:
    plan = _plan_masks(
        _slab_mm(
            SQUARE_MM,
            _rect(200, 100, 500, 400),
            _rect(300, 200, 400, 300),
            _rect(350, 0, 450, 250),
        )
    )
    (slab,) = _solids(plan)
    assert not plan.skipped and not slab.holes
    assert _net_mm2(slab) == 900_000
    prepare_solid(slab, 0)


@pytest.mark.usefixtures("without_shapely")
def test_vertex_on_slab_edge_opens_without_protruding() -> None:
    plan = _plan_masks(_slab_mm(SQUARE_MM, [(500, 0), (550, 100), (450, 100)]))
    (slab,) = _solids(plan)
    assert not plan.skipped and not slab.holes
    assert min(y for _, y in slab.shell) == 0
    assert abs(_net_mm2(slab) - 995_000) < 0.00001
    prepare_solid(slab, 0)


@pytest.mark.usefixtures("without_shapely")
@pytest.mark.parametrize("start", [0, -0.001])
def test_boundary_hole_is_cut_into_shell(start: float) -> None:
    bite = _rect(200, start, 300, 100)
    plan = _plan_masks(_slab_mm(SQUARE_MM[::-1], bite, _rect(500, 500, 600, 600)))
    (slab,) = _solids(plan)
    assert not plan.skipped and len(slab.holes) == 1
    assert len(slab.shell) == 8 and (200, 100) in slab.shell
    assert _net_mm2(slab) == 980_000
    prepare_solid(slab, 0)


@pytest.mark.usefixtures("without_shapely")
@pytest.mark.parametrize(
    "holes",
    [
        [_rect(400, 0, 500, 1000)],
        [
            _rect(100, 100, 400, 200),
            _rect(100, 300, 400, 400),
            _rect(100, 200, 200, 300),
            _rect(300, 200, 400, 300),
        ],
        [_rect(100, -2, 200, 100)],
        [_rect(100, -5, 105, 0)],
        [
            _rect(100, 100, 200, 200),
            _rect(200, 100, 300, 200),
            [(400, 400), (600, 600), (400, 600), (500, 400)],
        ],
    ],
    ids=["split", "island", "area_loss", "outside", "hidden_bowtie"],
)
def test_unsafe_integer_cut_keeps_original_error(holes: list[Ring]) -> None:
    plan = _plan_masks(_slab_mm(SQUARE_MM, *holes))
    assert not plan.buildings
    (skipped,) = plan.skipped
    assert "касается или пересекает границу" in skipped.reason


@pytest.mark.usefixtures("without_shapely")
def test_degenerate_hole_is_never_dropped() -> None:
    plan = _plan_masks(_slab_mm(SQUARE_MM, [(100, 0), (200, 0), (300, 0)]))
    assert not plan.buildings
    (skipped,) = plan.skipped
    assert "отверстие вырождено" in skipped.reason


def test_shapely_rejection_does_not_trigger_another_cut(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(cad_mask_ifc, "_cut_holes_mm", lambda outer, holes: None)
    plan = _plan_masks(_slab_mm(SQUARE_MM, _rect(100, 0, 200, 100)))
    assert not plan.buildings
    (skipped,) = plan.skipped
    assert "касается или пересекает границу" in skipped.reason


@pytest.mark.parametrize(
    ("outer", "holes"),
    [
        # Старый путь Shapely сравнивает площадь с суммой исходных вырезов.
        pytest.param(
            SQUARE_MM,
            [
                [(100, 100), (300, 100), (300, 300), (100, 300)],
                [(200, 200), (400, 200), (400, 400), (200, 400)],
            ],
            marks=pytest.mark.skipif(
                importlib.util.find_spec("shapely") is None, reason="Нужен Shapely"
            ),
        ),
        # После вычитания правая часть меньше 1 мм². Левую отдельно выдавать нельзя.
        (
            [(0, 0), (1000, 0), (1000, 500), (0, 500)],
            [[(800, 0), (999.999, 0), (999.999, 500), (800, 500)]],
        ),
    ],
    ids=["area_mismatch", "invalid_second_part"],
)
def test_unsafe_cut_reports_original_error_for_whole_slab(outer: Ring, holes: list[Ring]) -> None:
    plan = _plan_masks(_slab_mm(outer, *holes))
    assert not plan.buildings
    (skipped,) = plan.skipped
    assert "касается или пересекает границу" in skipped.reason


@pytest.mark.usefixtures("without_shapely")
def test_real_bowtie_is_still_rejected_for_all_kinds() -> None:
    bowtie = [(0, 0), (1000, 1000), (0, 1000), (500, 0)]
    for model, labels in (
        (_slab_mm(bowtie), ["Плита"]),
        (_wall_and_beam_mm(bowtie), ["Балка", "Вертикаль"]),
    ):
        plan = _plan_masks(model)
        assert not plan.buildings
        assert [item.reason.split()[0] for item in plan.skipped] == labels
        assert all("рёбра 0 и 2" in item.reason for item in plan.skipped)


def test_valid_slab_keeps_original_vertices(monkeypatch: pytest.MonkeyPatch) -> None:
    def unexpected(outer: Ring, holes: Sequence[Ring]) -> None:
        pytest.fail("Для корректной плиты нормализация не вызывается")

    monkeypatch.setattr(cad_mask_ifc, "_normalize_part_mm", unexpected)
    ring = [(0, 0), (250.125, 0), *SQUARE_MM[1:], (0, 0)]
    plan = _plan_masks(_slab_mm(ring))
    (slab,) = _solids(plan)
    assert slab.shell == ring and slab.key == "1:s1:1"
    assert not plan.skipped and _write(plan).written == {"floor_slab": 1}


def test_two_views_at_one_level_share_a_storey() -> None:
    other = _page(2, axes=_axes(), plan=_plan(floors=[2]))
    plan = _plan_masks(_assemble(_page(1, axes=_axes()), other))
    (storey,) = plan.buildings[0].storeys
    # Номера этажей у видов разные - подпись по отметке.
    assert storey.label == "Отметка +0,000"
    assert len({s.key for s in storey.solids}) == len(storey.solids) == 4
    assert (plan.views_exported, plan.storeys) == (2, 1)
    report = _write(plan)
    assert not report.skipped and sum(report.written.values()) == 4


def test_stack_of_floors_reuses_one_shape() -> None:
    stack = _plan(tops_mm=[3000, 6000], floors=[2, 3], uprights={"v1": [{"height_mm": 5600}]})
    stack["plates"] = {"s1": {"mm": 200}}
    model = _assemble(_page(1, axes=_axes(), plan=stack))
    plan = _plan_masks(model)
    assert [s.label for s in plan.buildings[0].storeys] == ["Этаж 2, +3,000", "Этаж 3, +6,000"]
    slabs = [s for s in _solids(plan) if s.kind == "floor_slab"]
    assert [(s.key, s.z_top) for s in slabs] == [("1:s1:1", 3000), ("1:s1:1", 6000)]
    assert not _write(plan).skipped


def test_mixed_volume_gives_two_separate_files() -> None:
    model = _mixed()
    grid, own = _plan_masks(model, "building"), _plan_masks(model, "volume")
    for plan, frame, sheet in ((grid, "building", "1"), (own, "volume", "2")):
        assert (plan.frame, plan.views_total, plan.views_exported) == (frame, 2, 1)
        assert {s.props["Вид"] for s in _solids(plan)} == {sheet}
        assert any("всего тома, включая виды вне файла" in note for note in plan.notes)
    (lost,) = grid.skipped
    assert lost.where == "Лист 2" and lost.reason.startswith(cad_mask_ifc.REASON_OWN_AXES)
    assert "Общих марок осей 0" in lost.reason
    assert own.skipped == (cad_mask_ifc.SkippedItem("Лист 1", cad_mask_ifc.REASON_ON_GRID),)


def test_same_body_has_its_own_id_in_each_frame() -> None:
    model = _assemble(_page(1, axes=_axes()))
    moved = model.model_copy(deep=True)
    for item in (*moved.views, *moved.floors):
        item.frame = "building"
    ids = []
    for plan in (_plan_masks(model), _plan_masks(moved, "building")):
        out = io.BytesIO()
        assert _write(plan, out).written == {"floor_slab": 1, "monolith_column": 1}
        products = r"=IFC(?:BUILDING|BUILDINGSTOREY|SLAB|COLUMN)\('([^']+)'"
        ids.append(set(re.findall(products, out.getvalue().decode())))
        assert len(ids[-1]) == 4
    assert not ids[0] & ids[1]


def test_solids_name_their_frame() -> None:
    model = _mixed()
    names = [
        {s.props["Система координат"] for s in _solids(_plan_masks(model, frame))}
        for frame in FRAMES
    ]
    assert names == [
        {f"Сетка здания, выпуск базы {RELEASE}"},
        {"Свои оси тома, не сетка здания"},
    ]


def test_missing_frame_gives_no_building() -> None:
    plan = _plan_masks(_assemble(_page(1, axes=_axes())), "building")
    assert plan.buildings == () and plan.views_exported == 0
    assert [item.where for item in plan.skipped] == ["Лист 1"]


def test_slab_stands_at_its_own_level() -> None:
    plates = {"s1": {"mm": 200, "top_mm": -150}}
    plan = _plan_masks(_assemble(_page(1, axes=_axes(), plan=_plan(plates=plates))))
    slab, column = _solids(plan)
    assert (slab.z_bottom, slab.z_top) == (-350, -150)
    assert column.z_bottom == plan.buildings[0].storeys[0].elevation_mm == 0


def test_foundation_keeps_its_kind() -> None:
    elements = [_element("s1", "foundation"), _element("v1", "column")]
    plan = _plan_masks(_assemble(_page(1, axes=_axes(), elements=elements)))
    assert _solids(plan)[0].kind == "foundation_slab"
    assert _write(plan).written == {"foundation_slab": 1, "monolith_column": 1}


def test_view_without_solids_is_named() -> None:
    empty = _page(2, axes=_axes(), elements=[_element("f1", "frame")])
    unread = _page(3, axes=_axes(), elements=[_element("t1", "stairs")])
    model = _assemble(_page(1, axes=_axes()), empty, unread)
    assert len(model.views) == 3 and list(model.excluded) == ["3"]
    # Причина под ключом листа может быть о другой его схеме, поэтому лист 3 назван и сам.
    assert [(item.where, item.reason) for item in _plan_masks(model).skipped] == [
        ("Лист 3", "Лестница в модель не входит: 1 шт."),
        ("Лист 2", cad_mask_ifc.REASON_NO_SOLIDS),
        ("Лист 3", cad_mask_ifc.REASON_NO_SOLIDS),
    ]


def test_repeat_is_a_note_only_when_the_source_is_in_the_file() -> None:
    repeated = [{"top_mm": 0, "sheet": "1", "area_m2": 1.0}]
    plan = _plan(uprights={"v1": []}, repeats={"s1": repeated, "v1": repeated})
    copy = _page(2, axes=_axes(), plan=plan)
    exported = _plan_masks(_assemble(_page(1, axes=_axes()), copy))
    assert exported.views_exported == 1 and not exported.skipped
    assert len(_solids(exported)) == 2
    assert sum("Лист 2. Повтор:" in note for note in exported.notes) == 2
    missing = _plan_masks(_assemble(copy))
    assert not missing.buildings and len(missing.skipped) == 2
    assert all(item.reason.startswith("Повтор:") for item in missing.skipped)


def test_missing_height_is_reported_once_even_if_the_view_is_empty() -> None:
    plan = _plan(uprights={"v1": [{"reason": "no_plate_above", "candidate_mm": 3200}]})
    page = _page(1, axes=_axes(), plan=plan, elements=[_element("v1", "wall")])
    model = _assemble(page)
    exported = _plan_masks(model)
    assert not exported.buildings
    (missing,) = exported.skipped
    assert missing.where == "Лист 1" and "без подтверждённой высоты" in missing.reason
    assert not any("без подтверждённой высоты" in note for note in exported.notes)


def test_explicit_slab_level_does_not_give_a_base_to_the_column() -> None:
    plan = _plan(tops_mm=[], plates={"s1": {"mm": 250, "top_mm": -300}})
    exported = _plan_masks(_assemble(_page(1, axes=_axes(), plan=plan)))
    (slab,) = _solids(exported)
    assert (slab.z_bottom, slab.z_top) == (-550, -300)
    (missing,) = exported.skipped
    assert "отметка основания" in missing.reason
    assert _write(exported).written == {"floor_slab": 1}


def test_small_real_height_gap_is_not_reported_as_zero() -> None:
    parts = [{"share": 0.5, "height_mm": 3000}, {"share": 0.5, "height_mm": 3010}]
    plan = _plan(uprights={"v1": parts})
    model = _assemble(_page(1, axes=_axes(), plan=plan))
    (gap,) = _plan_masks(model).skipped
    assert model.volume_gap_m3 == pytest.approx(0.005)
    assert "менее 0,1 м³" in gap.reason and "разной высоты" in gap.reason
    assert gap.where == "Лист 1, отметка +0,000"


def test_partly_counted_vertical_is_marked_in_the_file() -> None:
    parts = [
        {"share": 0.3, "height_mm": 6600},
        {"share": 0.1, "height_mm": 6500},
        {"share": 0.6, "reason": "no_plate_above"},
    ]
    stack = _plan(tops_mm=[0, 3600], floors=[1, 2], uprights={"v1": parts})
    plan = _plan_masks(_assemble(_page(1, axes=_axes(), plan=stack)))
    lower, upper = (s for s in _solids(plan) if s.kind == "monolith_column")
    share = "40 %, остальное на другом листе или без высоты"
    assert [s.props["Доля сечения в объёме тома"] for s in (lower, upper)] == [share, share]
    assert "Высота" not in lower.props
    note = str(upper.props["Высота"])
    assert "поставлена по меньшей" in note and "Над стеной или колонной нет плиты" in note
    out = io.BytesIO()
    _write(plan, out)
    assert out.getvalue().count(step_text(share).encode()) == 2
    assert out.getvalue().count(step_text(note).encode()) == 1


@pytest.mark.parametrize(
    ("share", "text"), [(0.004, "1 %"), (0.4, "40 %"), (0.996, "99 %"), (0.9999, None), (1, None)]
)
def test_part_of_a_section_is_never_shown_whole_or_empty(share: float, text: str | None) -> None:
    uprights = {"v1": [{"share": share, "height_mm": 3000}]}
    model = _assemble(_page(1, axes=_axes(), plan=_plan(uprights=uprights)))
    value = _solids(_plan_masks(model))[1].props.get("Доля сечения в объёме тома")
    assert value is None if text is None else str(value).startswith(f"{text}, ")


def test_kinds_are_mapped_explicitly() -> None:
    kinds = ["wall", "column", "pillar", "vertical", "core_candidate"]
    elements = [_element(f"v{i}", kind) for i, kind in enumerate(kinds)]
    uprights = {f"v{i}": [{"height_mm": 3000}] for i in range(len(kinds))}
    page = _page(
        1,
        axes=_axes(y=Y_MARKS),
        elements=elements,
        plan=_plan(uprights=uprights),
    )
    model = _assemble(page)
    plan = _plan_masks(model)
    solids = _solids(plan)
    assert [s.kind for s in solids] == [
        "monolith_wall",
        "monolith_column",
        "monolith_pylon",
        "vertical",
        "vertical",
    ]
    assert [s.props.get("Вид по маске") for s in solids] == [None] * 4 + [
        "Стена у проёма, предположение"
    ]
    assert not _write(plan).unmapped_kinds

    key = model.floors[0].verticals
    assert key is not None
    model.verticals_m[key][0].kind = "chimney"
    assert _write(_plan_masks(model)).unmapped_kinds == ("chimney",)


def test_every_solid_is_marked_preliminary() -> None:
    model = _assemble(_page(1, axes=_axes()), _page(2, axes=_axes()))
    model.floors[0].slabs[0].repeated_m2 = 0.54
    solids = _solids(_plan_masks(model))
    assert solids
    for solid in solids:
        assert solid.props["Статус"] == "Предварительно, не принято"
        assert solid.props["Том"] == "КР3.pdf"
        assert solid.props["Версия движка"] == "test"
        assert solid.props["Задание масок"] == str(model.job_id)
        assert solid.props["SHA-256 масок"] == "a" * 64
        assert solid.props["Схема"] == "Схема"
    assert solids[0].props["Площадь посчитана на другом листе, м²"] == "0,5"


def test_report_names_what_is_not_in_the_file() -> None:
    model: CadSheetBuildingRead = _assemble(
        _page(
            1,
            axes=_axes(),
            plan=_plan(uprights={"v1": [{"height_mm": 3000}, {"height_mm": None}]}),
        ),
        _page(2, axes=None),
    )
    model.omitted_zones = CadSheetOmittedRead(count=2, volume_m3=-1.26, without_volume=1)
    model.omitted_beams = CadSheetOmittedRead(count=0, volume_m3=0, without_volume=0)
    model.omitted_capitals = CadSheetOmittedRead(count=3, volume_m3=4, without_volume=0)
    plan = _plan_masks(model)
    reasons = {(item.where, item.reason) for item in plan.skipped}
    assert ("Лист 2", "На виде нет сетки осей") in reasons
    assert any(
        where == "Лист 1, отметка +0,000" and "высота не подтверждена" in reason
        for where, reason in reasons
    )
    notes = " ".join(plan.notes)
    assert model.note in notes and cad_mask_ifc.NOTE_NO_GRID in notes
    assert "Участки плит другой толщины в файл не вошли: 2 шт." in notes
    assert "-1,3 м³, без объёма 1 шт." in notes
    assert "Капители в файл не вошли: 3 шт., объём 4,0 м³." in notes
    assert "Балки" not in " ".join(n for n in plan.notes if n != model.note)
    assert "объём тел в файле может быть больше" in notes


def test_nothing_built_gives_no_building() -> None:
    plan = _plan_masks(_assemble(_page(1, axes=None)))
    assert plan.buildings == () and (plan.views_exported, plan.storeys) == (0, 0)


def test_accepted_model_keeps_its_file_name() -> None:
    out = io.BytesIO()
    _write(_plan_masks(_assemble(_page(1, axes=_axes()))), out)
    assert b"FILE_NAME('model.ifc'," in out.getvalue()
