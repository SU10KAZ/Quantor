"""3D тома по маскам КР: виды садятся по маркам осей, неподтверждённое названо, а не скрыто."""

from __future__ import annotations

import json
import math
import uuid
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, Mock

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.cad_monolith import MonolithPagesFile
from app.contracts.cad_project_context import CadProjectCoordinationContext
from app.contracts.cad_slab_preview import CadSheetBuildingRead
from app.models import DocumentRevision, Job, Project
from app.services import cad_geometry_cache, cad_sheet_building, cad_sheet_grid
from tests.conftest import FakeObjectStorage

Point = tuple[float, float]

# 100 мм в пункте: квадрат 10 × 10 pt — 1 м².
SCALE = {"confirmed": True, "mm_per_pt": 100.0}
X_MARKS = {"1": 100.0, "2": 200.0, "3": 300.0}
Y_MARKS = {"А": 300.0, "Б": 200.0}
SQUARE: list[Point] = [(110, 210), (120, 210), (120, 220), (110, 220), (110, 210)]
# Тот же квадрат в осях опорного вида: X = x, Y = −y, метры.
PLACED = [(11.0, -21.0), (12.0, -21.0), (12.0, -22.0), (11.0, -22.0), (11.0, -21.0)]


def _element(key: str, cls: str, ring: list[Point] = SQUARE, **details: object) -> dict[str, Any]:
    return {
        "id": key,
        "class": cls,
        "polygons_pt": [[[list(point) for point in ring]]],
        "details": details,
    }


def _plan(**changes: object) -> dict[str, Any]:
    return {
        "roi": None,
        "title": "Схема",
        "tops_mm": [0],
        "floors": [1],
        "plates": {"s1": {"mm": 200, "top_mm": 0}},
        "uprights": {"v1": [{"height_mm": 3000}]},
    } | changes


def _page(
    number: int,
    *,
    axes: dict[str, Any] | None = None,
    plan: dict[str, Any] | None = None,
    elements: list[dict[str, Any]] | None = None,
    status: str = "ok",
    without_masks: list[str] | None = None,
    **diagnostics: object,
) -> dict[str, Any]:
    if elements is None:
        elements = [_element("s1", "slab"), _element("v1", "column")]
    views = [plan or _plan()] if elements else []
    return {
        "page": number,
        "status": status,
        "sheet": {"kind": "combined"},
        "scale": SCALE,
        "axes": axes,
        "elements": elements,
        "diagnostics": {
            "plan_views": {"views": views, "without_masks": without_masks or []},
            **diagnostics,
        },
    }


def _axes(
    x: dict[str, float] = X_MARKS, y: dict[str, float] = Y_MARKS, **extra: object
) -> dict[str, Any]:
    return {"x_pt": x, "y_pt": y, **extra}


# Опорный вид — с наибольшим числом марок.
def _reference(**changes: Any) -> dict[str, Any]:
    return _page(1, axes=_axes(X_MARKS | {"4": 400.0}), **changes)


def _assemble(
    *pages: dict[str, Any],
    masked: set[int] | None = None,
    grid: CadProjectCoordinationContext | None = None,
    approved: set[int] | None = None,
) -> CadSheetBuildingRead:
    data = MonolithPagesFile.model_validate({"generator_version": "test", "pages": list(pages)})
    revision = DocumentRevision(
        id=uuid.uuid4(),
        document_id=uuid.uuid4(),
        source_filename="КР3.pdf",
        source_sha256="b" * 64,
    )
    return cad_sheet_building.assemble(
        data,
        {p["page"] for p in pages} if masked is None else masked,
        revision=revision,
        job_id=uuid.uuid4(),
        masks_sha256="a" * 64,
        grid=grid,
        approved=approved or (),
    )


def _points(model: CadSheetBuildingRead, view: str) -> list[Point]:
    return model.shapes_m[f"{view}:s1"][0][0]


def _close(actual: list[Point], expected: list[Point] = PLACED) -> None:
    for got, want in zip(actual, expected, strict=True):
        assert got == pytest.approx(want, abs=0.002)


def _moved(dx: float, dy: float) -> dict[str, Any]:
    ring = [(x + dx, y + dy) for x, y in SQUARE]
    return _page(
        2,
        axes=_axes(
            {k: v + dx for k, v in X_MARKS.items()},
            {k: v + dy for k, v in Y_MARKS.items()},
        ),
        elements=[_element("s1", "slab", ring), _element("v1", "column", ring)],
    )


async def test_read_json_reuses_cached_bytes_without_parsing_or_serializing(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, fake_storage: FakeObjectStorage
) -> None:
    monkeypatch.setenv("QUANTOR_GEOMETRY_CACHE_DIR", str(tmp_path / "geometry"))
    monkeypatch.setenv("QUANTOR_GEOMETRY_CACHE_VERSION", "test")
    project = Project(id=uuid.uuid4(), workspace_id=uuid.uuid4())
    revision = DocumentRevision(
        id=uuid.uuid4(), document_id=uuid.uuid4(), source_filename="Том.pdf", source_sha256="b" * 64
    )
    job = Job(id=uuid.uuid4(), attempt=1)
    inputs = cad_sheet_building._Inputs(revision, job, "a" * 64, [1], {1}, {1}, set())
    document = MonolithPagesFile.model_validate(
        {"generator_version": "test", "pages": [_reference()]}
    )
    load = AsyncMock(return_value=document)
    monkeypatch.setattr(cad_sheet_building, "_prepare_inputs", AsyncMock(return_value=inputs))
    monkeypatch.setattr(cad_sheet_building, "_document", load)
    session = Mock(spec=AsyncSession)
    session.scalar.return_value = None

    data, etag = await cad_sheet_building.read_json(session, fake_storage, project, revision.id)
    model = CadSheetBuildingRead.model_validate_json(data)
    assert model.revision_id == revision.id and model.job_id == job.id and model.floors
    key = cad_sheet_building._cache_key(project, inputs, None, cad_sheet_grid.NO_RELEASE)
    address = cad_geometry_cache._address(cad_sheet_building._CACHE_NAMESPACE, key)
    assert etag == f'"{address[:32]}"'
    assert await cad_geometry_cache.read(cad_sheet_building._CACHE_NAMESPACE, key) == data

    validate = Mock(side_effect=AssertionError("Повторный разбор JSON"))
    serialize = Mock(side_effect=AssertionError("Повторная сериализация"))
    monkeypatch.setattr(CadSheetBuildingRead, "model_validate_json", validate)
    monkeypatch.setattr(CadSheetBuildingRead, "model_dump_json", serialize)
    repeat = await cad_sheet_building.read_json(session, fake_storage, project, revision.id)
    assert repeat == (data, etag)

    # Пока ждали блокировку, другой запрос успел сохранить модель.
    monkeypatch.setattr(cad_geometry_cache, "read", AsyncMock(side_effect=[None, data]))
    assert await cad_sheet_building.read_json(session, fake_storage, project, revision.id) == repeat
    load.assert_awaited_once()
    validate.assert_not_called()
    serialize.assert_not_called()


def test_two_views_with_a_shift_fall_on_the_same_place() -> None:
    model = _assemble(_reference(), _moved(50, 70))
    assert (model.views_total, model.views_seated, model.reference) == (2, 2, "1")
    _close(_points(model, "1"))
    _close(_points(model, "2"))
    (_, second) = model.views
    assert (second.common_axes, second.residual_mm) == ((3, 2), 0)
    assert model.accepted is False and "не проверено" in model.note
    assert (model.filename, model.excluded) == ("КР3.pdf", {})
    assert (model.slabs_m3, model.verticals_m3) == pytest.approx((0.4, 6.0))


def test_volumes_are_split_by_accepted_sheets() -> None:
    model = _assemble(_reference(), _moved(50, 70), approved={2})
    assert {v.view: v.sheet_accepted for v in model.views} == {"1": False, "2": True}
    split = model.split
    assert split is not None
    assert split.slabs_accepted_m3 and split.slabs_review_m3
    assert split.verticals_accepted_m3 and split.verticals_review_m3
    assert split.slabs_accepted_m3 + split.slabs_review_m3 == pytest.approx(model.slabs_m3)
    verticals = split.verticals_accepted_m3 + split.verticals_review_m3
    assert verticals == pytest.approx(model.verticals_m3)
    # Принятых листов нет - величины нет, а не 0.
    waiting = _assemble(_reference()).split
    assert waiting is not None and waiting.slabs_accepted_m3 is None
    assert waiting.slabs_review_m3 is not None


def _rotated(rotation: int) -> dict[str, Any]:
    """Тот же план, начерченный повёрнутым на 90°: x' = 500 − y, y' = x + 40."""
    ring = [(500 - y, x + 40) for x, y in SQUARE]
    numbers = {k: v + 40 for k, v in X_MARKS.items()}
    letters = {k: 500 - v for k, v in Y_MARKS.items()}
    # При rotation_deg=90 семейство x измерено по y листа; без поворота — буквы попадают в x_pt.
    x_pt, y_pt = (numbers, letters) if rotation == 90 else (letters, numbers)
    elements = [_element("s1", "slab", ring), _element("v1", "column", ring)]
    return _page(2, axes=_axes(x_pt, y_pt, rotation_deg=rotation), elements=elements)


@pytest.mark.parametrize("rotation", [0, 90])
def test_rotated_grid_is_turned_back(rotation: int) -> None:
    model = _assemble(_reference(), _rotated(rotation))
    assert model.views_seated == 2
    _close(_points(model, "2"))
    assert model.views[1].common_axes == (3, 2)


def test_tilted_grid_is_straightened_before_seating() -> None:
    c, s = math.cos(math.radians(12)), math.sin(math.radians(12))
    ring = [(x * c - y * s, x * s + y * c) for x, y in SQUARE]
    elements = [_element("s1", "slab", ring), _element("v1", "column", ring)]
    model = _assemble(_reference(), _page(2, axes=_axes(tilt_deg=12), elements=elements))
    _close(_points(model, "2"))


@pytest.mark.parametrize(
    ("axes", "reason"),
    [
        (None, "На виде нет сетки осей"),
        (_axes(y={}), "по обеим сторонам сетки"),
        (_axes(y={"Я": 100.0}), "только по одной стороне сетки"),
        (_axes({"1": 100.0}, {"А": 300.0}), "Общих марок осей 2, нужно не меньше 3"),
        # Зеркало: с разворотом цифры сходятся все, но буква — любая одна, и оба места равны.
        (_axes({k: 500 - v for k, v in X_MARKS.items()}), "Место неоднозначно: 4 марок"),
        (_axes({"1": 100.0, "2": 230.0, "3": 390.0}), "Место неоднозначно"),
    ],
)
def test_view_that_cannot_be_seated_is_named(axes: dict[str, Any] | None, reason: str) -> None:
    model = _assemble(_reference(), _page(2, axes=axes))
    assert (model.views_total, model.views_seated) == (2, 1)
    (why,) = model.excluded["2"]
    assert reason in why
    assert [f.view for f in model.floors] == ["1"]


def test_disputing_mark_does_not_move_the_view_and_is_named() -> None:
    model = _assemble(_reference(), _page(2, axes=_axes(X_MARKS | {"3": 301.0})))
    _close(_points(model, "2"))
    view = model.views[1]
    assert (view.common_axes, view.residual_mm) == ((2, 2), 0)
    assert view.frame_note == "Марки осей стоят иначе и не учтены: 3"


def test_minority_of_common_marks_is_not_a_place() -> None:
    letters = {name: 100.0 * i for i, name in enumerate("АБВГ", 1)}
    numbers = {str(i): 100.0 * i for i in range(1, 6)}
    wrong = {"3": 330.0, "4": 470.0, "5": 590.0}, {"В": 340.0, "Г": 460.0}
    model = _assemble(
        _page(1, axes=_axes(numbers, letters)),
        _page(2, axes=_axes(numbers | wrong[0], letters | wrong[1])),
    )
    assert model.excluded["2"] == ["Опорный вид 1: Сошлось марок осей 4 из 9 общих"]


def test_view_is_seated_through_its_neighbour() -> None:
    far = _page(3, axes=_axes({"7": 700.0, "8": 800.0}, {"Б": 200.0}))
    model = _assemble(_reference(), far, _page(4, axes=_axes({"2": 200.0, "3": 300.0, "7": 700.0})))
    # Лист 3 и опорный делят одну марку; посаженный позже лист 4 приносит ось 7.
    assert model.excluded == {"3": ["Опорный вид 1: Общих марок осей 2, нужно не меньше 3"]}
    near = _page(4, axes=_axes({"2": 200.0, "3": 300.0, "7": 700.0, "8": 800.0}))
    model = _assemble(_reference(), far, near)
    _close(_points(model, "3"))
    assert [v.frame_note for v in model.views if v.view == "3"] == ["Посажен через марки видов 4"]


def test_view_without_a_level_is_not_placed() -> None:
    plan = _plan(tops_mm=[], reason="ambiguous_levels")
    model = _assemble(_reference(), _page(2, axes=_axes(), plan=plan))
    assert model.views_seated == 1
    assert model.excluded["2"] == ["Вид без отметки. Отметка плиты прочитана двояко"]


def test_explicit_level_conflict_overrides_the_read_numbers() -> None:
    model = _assemble(_reference(plan=_plan(reason="ambiguous_levels")))
    assert not model.floors and not model.views
    assert model.excluded == {"1": ["Отметка плиты прочитана двояко"]}


def test_isolated_view_without_level_cannot_displace_a_usable_plan() -> None:
    isolated = _reference(plan=_plan(tops_mm=[], reason="ambiguous_levels"))
    axes = _axes({"11": 100.0, "12": 200.0}, {"Ш": 300.0, "Щ": 200.0})
    model = _assemble(isolated, _page(2, axes=axes))
    assert model.reference == "2" and list(model.excluded) == ["1"]
    _close(_points(model, "2"))


def test_duplicate_plan_is_read_once_unless_the_levels_conflict() -> None:
    page = _page(1, axes=_axes(), plan_views={"views": [_plan(), _plan()]})
    model = _assemble(page)
    assert model.views_total == model.views_seated == 1
    assert (model.slabs_m3, model.verticals_m3) == pytest.approx((0.2, 3.0))
    page["diagnostics"]["plan_views"]["views"][1]["tops_mm"] = [3000]
    refused = _assemble(page)
    assert not refused.floors and "противоречат" in refused.excluded["1"][0]


@pytest.mark.parametrize("top", [0, -150])
def test_only_the_plate_with_its_own_level_is_placed(top: int) -> None:
    plates = {"s1": {"mm": 200, "top_mm": top}, "s2": {"mm": 250}}
    plan = _plan(tops_mm=[], reason="no_level", plates=plates)
    elements = [_element("s1", "slab"), _element("s2", "slab"), _element("v1", "column")]
    model = _assemble(_reference(plan=plan, elements=elements))
    (floor,) = model.floors
    assert floor.top_mm == top and list(model.shapes_m) == ["1:s1"]
    assert model.verticals_m == {} and floor.verticals is None
    assert model.slabs_m3 == pytest.approx(0.2)
    assert len(model.excluded["1"]) == 2
    assert "отметка основания" in model.excluded["1"][1]


@pytest.mark.parametrize(
    "changes",
    [
        {"floors": [1, 2]},
        {"reason": "stamp_disputed"},
        {"plates": {"s1": {"mm": 200, "top_mm": 0, "confirmed": False}}},
        {"plates": {"s1": {"mm": 200, "top_mm": 0}, "s2": {"mm": 200, "top_mm": 3000}}},
        {"plates": {"s1": {"candidate_mm": 200, "top_mm": 0}}},
    ],
)
def test_local_plate_level_does_not_resolve_conflicts(changes: dict[str, object]) -> None:
    model = _assemble(_reference(plan=_plan(tops_mm=[], **changes)))
    assert not model.floors and not model.shapes_m and model.excluded["1"]


def test_damaged_mask_does_not_remove_an_independent_body() -> None:
    broken = _element("v1", "column", SQUARE[:-1])
    model = _assemble(_reference(elements=[_element("s1", "slab"), broken]))
    assert model.slabs_m3 == pytest.approx(0.2)
    assert model.verticals_m == {} and model.verticals_m3 == 0
    assert model.excluded == {"1": ["Проверьте границы повреждённых контуров: 1 шт."]}
    empty = _assemble(_reference(elements=[broken]))
    assert not empty.views and not empty.floors
    assert empty.excluded == {"1": ["Проверьте границы контуров вида"]}


def test_unconfirmed_scale_and_unpublished_masks_are_named() -> None:
    unscaled = _page(2, axes=_axes()) | {"scale": {"confirmed": False, "mm_per_pt": 100.0}}
    model = _assemble(_reference(), unscaled, _page(3, axes=_axes()), masked={1, 2})
    assert model.excluded["2"] == ["Масштаб вида не подтверждён"]
    assert model.excluded["3"] == ["Контуры листа не сохранены: постройте контуры тома заново"]


@pytest.mark.parametrize(
    ("parts", "reason"),
    [
        ([{"reason": "no_plate_above"}], "Над стеной или колонной нет плиты"),
        ([{"reason": "above_thickness_unknown", "candidate_mm": 3000}], "толщина плиты над"),
        ([], "Повтор: стена или колонна показана"),
    ],
)
def test_vertical_without_any_confirmed_height_stays_out(
    parts: list[dict[str, object]], reason: str
) -> None:
    model = _assemble(_reference(plan=_plan(uprights={"v1": parts})))
    (floor,) = model.floors
    assert floor.verticals is None and model.verticals_m == {} and model.verticals_m3 == 0
    assert len(floor.slabs) == 1
    (why,) = model.excluded["1"]
    assert reason in why and why.endswith(": 1 шт.")


def test_vertical_with_parts_of_different_height_takes_the_lowest() -> None:
    parts = [
        {"share": 0.5, "height_mm": 3000},
        {"share": 0.25, "height_mm": 2800},
        {"share": 0.25, "reason": "no_plate_above"},
    ]
    model = _assemble(_reference(plan=_plan(uprights={"v1": parts})))
    (floor,) = model.floors
    (vertical,) = model.verticals_m[floor.verticals or ""]
    assert vertical.height_mm == 2800
    different, bare = floor.vertical_gaps
    assert (
        "разной высоты" in different.reason and "Над стеной или колонной нет плиты" in bare.reason
    )
    # Поставлено 0,75 м² × 2,8 м, не хватает 0,5 м² × 0,2 м; часть без высоты — без объёма.
    assert model.verticals_m3 == pytest.approx(0.75 * 2.8)
    assert different.count == 1
    assert different.volume_gap_m3 == pytest.approx(0.1)
    assert (bare.count, bare.volume_gap_m3) == (1, None)
    assert model.volume_gap_m3 == pytest.approx(0.1)


def test_gap_of_a_pack_belongs_to_its_last_floor() -> None:
    parts = [{"share": 0.5, "height_mm": 6600}, {"share": 0.5, "height_mm": 6500}]
    plan = _plan(tops_mm=[0, 3600], floors=[1, 2], uprights={"v1": parts})
    model = _assemble(_reference(plan=plan))
    heights = [model.verticals_m[f.verticals or ""][0].height_mm for f in model.floors]
    assert heights == [3400, 3100]
    assert [len(f.vertical_gaps) for f in model.floors] == [0, 1]
    assert model.verticals_m3 + model.volume_gap_m3 == pytest.approx(6.55)


def test_height_note_stays_on_the_last_floor_of_equal_ones() -> None:
    # Высота обоих этажей одна: набор последнего отличается только пометкой.
    parts = [{"share": 0.5, "height_mm": 6800}, {"share": 0.5, "reason": "no_plate_above"}]
    plan = _plan(tops_mm=[0, 3600], floors=[1, 2], uprights={"v1": parts})
    model = _assemble(_reference(plan=plan))
    lower, upper = (model.verticals_m[f.verticals or ""][0] for f in model.floors)
    assert lower.height_mm == upper.height_mm == 3400
    assert lower.counted_share == upper.counted_share == 0.5
    assert lower.height_note is None
    assert "Над стеной или колонной нет плиты" in (upper.height_note or "")
    assert [len(f.vertical_gaps) for f in model.floors] == [0, 1]


def test_parts_of_the_plate_are_counted_but_not_drawn() -> None:
    elements = [
        _element("s1", "slab"),
        _element("z1", "zone", mm=500),
        _element("b1", "beam", volume_below_slab_m3=0.3),
        _element("b2", "beam", reason="no_own_label"),
        _element("c1", "capital", evidence={"extra_m3": 0.2}),
        _element("c2", "frame", reason="capital_no_dimension"),
        _element("t1", "stairs"),
    ]
    plates = {"s1": {"mm": 200, "top_mm": 0, "zones": [1, 2]}}
    model = _assemble(_reference(plan=_plan(plates=plates, uprights={}), elements=elements))
    assert list(model.shapes_m) == ["1:s1"] and model.verticals_m == {}
    found = [model.omitted_zones, model.omitted_beams, model.omitted_capitals]
    # Участок 2 движок прочитал, но маски не дал.
    assert [(o.count, o.without_volume) for o in found] == [(2, 1), (2, 1), (2, 1)]
    assert [o.volume_m3 for o in found] == pytest.approx([0.3, 0.3, 0.2])
    assert model.excluded["1"] == ["Лестница в модель не входит: 1 шт."]


def test_plate_without_thickness_stays_out() -> None:
    plates = {"s1": {"mm": None, "reason": "no_label", "candidate_mm": 300}}
    model = _assemble(_reference(plan=_plan(plates=plates)))
    assert model.floors[0].slabs == [] and model.slabs_m3 == 0
    assert "Плита без подтверждённой толщины" in model.excluded["1"][0]


@pytest.mark.parametrize("labelled", [0, 7200])
def test_sheet_of_several_floors_is_placed_on_each(labelled: int) -> None:
    plan = _plan(
        tops_mm=[0, 3600, 7200],
        floors=[2, 3, 4],
        plates={"s1": {"mm": 200, "top_mm": labelled}},
        # Сумма трёх этажей: 3400 + 3400 + 3100.
        uprights={"v1": [{"height_mm": 9900}]},
    )
    model = _assemble(_reference(plan=plan))
    assert [(f.floor, f.top_mm) for f in model.floors] == [(2, 0), (3, 3600), (4, 7200)]
    assert [s.top_mm for f in model.floors for s in f.slabs] == [0, 3600, 7200]
    heights = [model.verticals_m[f.verticals or ""][0].height_mm for f in model.floors]
    assert heights == [3400, 3400, 3100]
    # Одинаковые этажи ссылаются на один набор.
    assert model.floors[0].verticals == model.floors[1].verticals != model.floors[2].verticals
    assert (model.slabs_m3, model.verticals_m3) == pytest.approx((0.6, 9.9))


def test_repeated_storey_is_not_placed_twice() -> None:
    repeat = [{"top_mm": 0, "sheet": "9", "area_m2": 1.0}]
    plan = _plan(
        tops_mm=[0, 3600],
        floors=[1, 2],
        uprights={"v1": [{"height_mm": 3000}]},
        repeats={"s1": repeat, "v1": repeat},
    )
    model = _assemble(_reference(plan=plan))
    (floor,) = model.floors
    assert (floor.top_mm, len(floor.slabs)) == (3600, 1)
    assert model.verticals_m[floor.verticals or ""][0].height_mm == 3000
    assert model.excluded["1"] == ["Повтор: плита этажа показана на листе 9: 1 шт."]


@pytest.mark.parametrize("area", [1.0, 0.5])
def test_vertical_only_pack_needs_no_split_after_a_full_repeat(area: float) -> None:
    plan = _plan(
        tops_mm=[0, 3600],
        floors=[1, 2],
        plates={},
        repeats={"v1": [{"top_mm": 0, "sheet": "1", "area_m2": area}]},
    )
    model = _assemble(_page(2, axes=_axes(), plan=plan, elements=[_element("v1", "column")]))
    if area < 1:
        assert not model.floors and "нельзя разложить" in model.excluded["2"][0]
        return
    (floor,) = model.floors
    assert (floor.floor, floor.top_mm) == (2, 3600)
    assert model.verticals_m[floor.verticals or ""][0].height_mm == 3000
    assert not floor.vertical_gaps and not model.excluded
    assert model.verticals_m3 == pytest.approx(3.0)


def test_only_a_whole_labelled_zone_can_replace_a_plate_without_thickness() -> None:
    plate = {"mm": None, "reason": "zone_labels", "zones": [1]}
    plan = _plan(plates={"s1": plate}, uprights={})
    elements = [_element("s1", "slab"), _element("z1", "zone", mm=350, top_mm=0)]
    model = _assemble(_reference(plan=plan, elements=elements))
    (slab,) = model.floors[0].slabs
    assert (slab.shape, slab.thickness_mm) == ("1:s1", 350)
    assert model.slabs_m3 == pytest.approx(0.35)
    assert not model.excluded and not model.omitted_zones.count
    assert model.omitted_zones.volume_m3 == 0
    # Равенства площадей недостаточно.
    shifted = [(x + 1, y) for x, y in SQUARE]
    for zone in (
        _element("z1", "zone", shifted, mm=350, top_mm=0),
        _element("z1", "zone", mm=350, top_mm=3000),
        _element("z1", "zone", mm=350),
        _element("z2", "zone", mm=350, top_mm=0),
    ):
        refused = _assemble(_reference(plan=plan, elements=[elements[0], zone]))
        assert not refused.floors and refused.excluded["1"] and refused.omitted_zones.count


def test_only_a_small_ring_already_cut_from_the_plate_leaves_review() -> None:
    hole: list[Point] = [(112, 212), (114, 212), (114, 214), (112, 214), (112, 212)]
    slab = _element("s1", "slab")
    slab["polygons_pt"][0].append(hole)
    elements = [
        slab,
        _element("r1", "review", hole, reason="small_ring"),
        _element("r2", "review", reason="small_ring"),
        _element("r3", "review", reason="covered_opening"),
        _element("r4", "perimeter_review"),
    ]
    model = _assemble(_reference(elements=elements))
    assert model.floors[0].slabs[0].holes == 1
    assert model.excluded == {"1": ["На проверке у человека: 2 шт.", "Проём не вырезан: 1 шт."]}


def test_partly_repeated_body_is_drawn_whole_and_counted_once() -> None:
    plan = _plan(
        uprights={"v1": [{"share": 0.25, "height_mm": 3000}]},
        repeats={"s1": [{"top_mm": 0, "sheet": "9", "area_m2": 0.4}]},
    )
    model = _assemble(_reference(plan=plan))
    (slab,) = model.floors[0].slabs
    assert (slab.area_m2, slab.repeated_m2) == pytest.approx((1.0, 0.4))
    assert (model.slabs_m3, model.verticals_m3) == pytest.approx((0.12, 0.75))
    _close(_points(model, "1"))


def test_sheet_without_masks_is_listed_and_counted() -> None:
    empty = _page(
        29,
        elements=[],
        status="scale_unconfirmed",
        without_masks=["Фундаментная плита", "Стены −2 этажа"],
    )
    titled = _page(2, axes=_axes(), without_masks=["Покрытие"])
    model = _assemble(_reference(), titled, empty)
    assert (model.views_total, model.views_seated) == (5, 2)
    assert model.excluded["29"] == [
        "Схема «Фундаментная плита» без контуров. Масштаб листа не подтверждён",
        "Схема «Стены −2 этажа» без контуров. Масштаб листа не подтверждён",
    ]
    assert model.excluded["2"] == ["Схема «Покрытие» без контуров. Причина не записана"]


def test_skipped_view_is_listed_and_counted() -> None:
    page = _page(10, axes=_axes(), view_skipped={"2": "missing_slab", "3": "weak_hatch"})
    model = _assemble(_reference(), page)
    assert (model.views_total, model.views_seated) == (4, 2)
    assert model.excluded["10.2"] == ["Вид 2 листа 10 не построен: плита на виде не найдена"]
    assert "штриховка" in model.excluded["10.3"][0]


REGION = {"roi": 1, "bounds_norm": [0, 0, 1, 1], "axes": _axes(), "building_axes": {}}


def test_elements_bound_by_roi_or_unique_plan_id_are_not_lost() -> None:
    elements = [
        _element("s1", "slab", roi=1),
        _element("v1", "column"),
        _element("v2", "wall", roi=2),
    ]
    plan = _plan(roi=1, uprights={key: [{"height_mm": 3000}] for key in ("v1", "v2")})
    page = _page(
        1, elements=elements, plan=plan, region_candidates=[REGION], view_scales={"1": SCALE}
    )
    model = _assemble(page)
    _close(_points(model, "1.1"))
    assert [v.id for v in model.verticals_m["1.1"]] == ["v1"]
    assert model.excluded == {"1": ["Не определено, к какому виду относятся элементы: 1 шт."]}


def test_unscaled_building_and_skipped_region_are_counted_once() -> None:
    page = _page(
        2,
        elements=[_element("s1", "slab", view="2.1.7")],
        plan_views={"unscaled": {"1.7": "План"}},
        view_skipped={"1": "missing_slab", "2": "weak_hatch"},
    )
    model = _assemble(page)
    assert model.views_total == 2 and list(model.excluded) == ["2.1.7", "2.2"]


@pytest.mark.parametrize(
    ("scales", "unscaled", "key", "reason"),
    [
        ({"1.1": SCALE, "1.7": SCALE}, {}, "2.1", "сетки нескольких корпусов: 2"),
        ({"1": {"1": SCALE, "7": SCALE}}, {}, "2.1", "Масштаб вида не подтверждён"),
        ({"1.1": SCALE}, {"1.7": "План"}, "2.1.7", "Масштаб вида неоднозначен. План"),
    ],
)
def test_view_of_two_buildings_does_not_break_the_volume(
    scales: dict[str, Any], unscaled: dict[str, str], key: str, reason: str
) -> None:
    page = _page(2, elements=[_element("1-s1", "slab", view="2.1.7")])
    views = [] if unscaled else [_plan(roi=1)]
    page["diagnostics"] = {
        "plan_views": {"views": views, "unscaled": unscaled},
        "view_scales": scales,
        "region_candidates": [REGION],
    }
    model = _assemble(_reference(), page)
    assert (model.views_total, model.views_seated) == (2, 1)
    assert list(model.excluded) == [key] and reason in model.excluded[key][0]


def test_view_of_one_building_out_of_two_is_placed() -> None:
    page = _page(2, elements=[_element("s1", "slab", view="2.1.7")])
    page["diagnostics"] = {
        "plan_views": {"views": [_plan(roi=1)]},
        "view_scales": {"1.7": SCALE},
        "region_candidates": [REGION],
    }
    model = _assemble(_reference(), page)
    _close(_points(model, "2.1"))


def test_skipped_building_is_not_reported_for_an_explicitly_bound_mask() -> None:
    page = _page(
        2,
        elements=[_element("s1", "slab", view="2.1.7")],
        plan=_plan(roi=1),
        view_scales={"1.7": SCALE},
        region_candidates=[REGION],
        view_skipped={"1.7": "missing_slab", "1.8": "weak_hatch"},
    )
    model = _assemble(page)
    assert model.views_total == 2 and list(model.excluded) == ["2.1.8"]
    _close(_points(model, "2.1"))


def test_disputed_plate_is_not_a_body_even_with_a_thickness() -> None:
    slab = _element("s1", "slab", reason="slab_unconfirmed")
    model = _assemble(_reference(elements=[slab, _element("v1", "column")]))
    assert not model.shapes_m and model.slabs_m3 == 0
    assert model.verticals_m3 == pytest.approx(3.0)
    assert model.excluded["1"] == ["Край плиты не подтверждён, в модель не вошла: 1 шт., 1.0 м²"]


def test_sheet_of_an_old_engine_and_empty_plan_are_counted() -> None:
    old = _page(2, axes=_axes()) | {"diagnostics": {}}
    empty = _page(3, elements=[], status="scale_unconfirmed")
    model = _assemble(_reference(), old, empty)
    assert (model.views_total, model.views_seated) == (3, 1)
    assert list(model.excluded) == ["2", "3"]


@pytest.mark.parametrize("seated", [True, False])
def test_plate_with_unconfirmed_edge_is_named_with_its_area(seated: bool) -> None:
    edge = _element("r1", "review", reason="slab_unconfirmed")
    plan = _plan(plates={"r1": {"mm": None, "confirmed": False}})
    axes = _axes() if seated else _axes({"9": 100.0}, {"Я": 100.0})
    page = _page(2, axes=axes, plan=plan, elements=[edge])
    model = _assemble(_reference(), page)
    assert "Край плиты не подтверждён, в модель не вошла: 1 шт., 1.0 м²" in model.excluded["2"]
    assert not any(key.startswith("2") for key in model.shapes_m)
    assert [f.view for f in model.floors] == ["1"]


def test_beams_use_one_net_model_in_quantities_and_ifc(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from app.services import cad_beam_model, cad_mask_ifc, cad_sheet_volumes

    page = _reference(
        elements=[
            _element("s1", "slab"),
            _element("b1", "beam", volume_below_slab_m3=8),
            _element("b2", "beam"),
        ]
    )
    data = MonolithPagesFile.model_validate({"generator_version": "test", "pages": [page]})
    revision = DocumentRevision(
        id=uuid.uuid4(), document_id=uuid.uuid4(), source_filename="Том.pdf", source_sha256="b" * 64
    )

    def generate(payload: bytes, pdf: Path, sha: str) -> cad_beam_model._Output:
        own = json.loads(payload)["frames"][0]["floors"][0]
        assert own["transform"] == pytest.approx([0.1, 0, 0, -0.1, 0, 0])
        assert sha == revision.source_sha256
        return cad_beam_model._Output.model_validate(
            {
                "schema": "cad_beams.output.v1",
                "version": "cad_beams.v1",
                "floors": [
                    {
                        "view": "1",
                        "top": 0,
                        "deduction": 0.06,
                        "slab": [[[[11, -21.3], [12, -21.3], [12, -22], [11, -22], [11, -21.3]]]],
                        "beams": [
                            {
                                "id": "b1",
                                "width_mm": 300,
                                "height_mm": 600,
                                "top_mm": 100,
                                "bottom_mm": -500,
                                "source": "разрез 1–1",
                                "volume_m3": 0.18,
                                "polygons_m": [
                                    [[[11, -21], [12, -21], [12, -21.3], [11, -21.3], [11, -21]]]
                                ],
                            }
                        ],
                    }
                ],
            }
        )

    monkeypatch.setattr(cad_beam_model, "_generate", generate)
    model = cad_sheet_building.assemble(
        data,
        {1},
        revision=revision,
        job_id=uuid.uuid4(),
        masks_sha256="a" * 64,
        pdf_path=tmp_path / "source.pdf",
    )
    assert model.slabs_m3 == pytest.approx(0.14)
    assert model.beams_m3 == pytest.approx(0.18)
    assert model.split and model.split.beams_review_m3 == pytest.approx(0.18)
    assert model.omitted_beams.count == model.omitted_beams.without_volume == 1
    vs = cad_sheet_volumes.calculate(data, "a" * 64, {1}, model=model)
    assert vs.volumes_m3 == pytest.approx({"slab": 0.14, "beam": 0.18})
    assert vs.total_m3 == pytest.approx(0.32)
    assert [g.elements for g in vs.not_counted if g.kind == "beam"] == [["b2"]]
    with pytest.raises(ValueError, match="другой публикации"):
        cad_sheet_volumes.calculate(data, "c" * 64, {1}, model=model)
    plan = cad_mask_ifc.plan_masks(model, "volume")
    (beam,) = [s for s in plan.buildings[0].storeys[0].solids if s.kind == "beam"]
    assert (beam.z_bottom, beam.z_top) == (-500, 100)
    assert beam.props["Балка"] == "b1"
