"""Общий вид здания для 3D: чистая сборка этажей без базы и хранилища."""

from __future__ import annotations

import dataclasses
import math
import uuid
from typing import Any

import pytest

from app.contracts.cad import CadFrameRead
from app.contracts.cad_building3d import CadBuilding3dFloorRead
from app.contracts.cad_constructions import CadConstructionProps, CadSheetLevelsRead, WallsDocument
from app.contracts.cad_floor3d import WallsFloorExtras
from app.services import cad_building3d as b3d
from app.services import cad_building3d_assembly as assembly
from app.services import cad_site_cores
from app.services.cad_constructions import ProjectSlab
from tests.test_cad_floor3d import (
    BASE,
    NO_LEVELS,
    PARTITION_ID,
    build_with_partition,
    document_with_partition,
    heights,
    raw_document,
    raw_extras,
)


def sheet(
    *, overrides: CadSheetLevelsRead = NO_LEVELS, order: tuple[float, float, int, int] | None = None
) -> b3d.SheetRef:
    return b3d.SheetRef(
        job_id=uuid.uuid4(),
        revision_id=uuid.uuid4(),
        document_id=uuid.uuid4(),
        page_index=(order or (0.0, 0.0, 0, 1))[2],
        view=1,
        label="АР · лист 1",
        order=order or (0.0, 0.0, 0, 1),
        overrides=overrides,
        walls_key="k",
    )


def circle(count: int, radius: float = 10000.0) -> list[list[float]]:
    return [
        [radius * math.cos(2 * math.pi * i / count), radius * math.sin(2 * math.pi * i / count)]
        for i in range(count)
    ]


def floor_of(raw: dict[str, Any], extras: dict[str, Any] | None) -> CadBuilding3dFloorRead:
    document = WallsDocument.model_validate(raw)
    parsed = WallsFloorExtras.model_validate({} if extras is None else extras)
    floor, _warnings = b3d.build_floor(sheet(), document, parsed, None)
    return floor


# ------------------------------------------------------------------ упрощение контура


def test_small_ring_is_kept_and_closing_point_is_dropped() -> None:
    ring = [[0.0, 0.0], [10.0, 0.0], [10.0, 5.0], [0.0, 5.0], [0.0, 0.0]]
    assert b3d.simplify_ring(ring) == [[0.0, 0.0], [10.0, 0.0], [10.0, 5.0], [0.0, 5.0]]


def test_big_ring_is_simplified_to_at_most_200_points_within_original_points() -> None:
    ring = circle(5000)
    simplified = b3d.simplify_ring(ring)
    assert 3 <= len(simplified) <= b3d.MAX_OUTLINE_POINTS
    originals = {(x, y) for x, y in ring}
    assert all((x, y) in originals for x, y in simplified)
    box = b3d.bbox_of([simplified])
    assert box is not None and box[2] == pytest.approx(10000.0, abs=50.0)


def test_noisy_ring_still_fits_the_limit() -> None:
    ring = [[x + (i % 7) * 3.0, y + (i % 5) * 3.0] for i, (x, y) in enumerate(circle(3000))]
    assert len(b3d.simplify_ring(ring, 50)) <= 50


def test_collinear_points_collapse_to_corners() -> None:
    ring: list[list[float]] = []
    for i in range(300):
        ring.append([float(i * 10), 0.0])
    for i in range(300):
        ring.append([2990.0, float(i * 10)])
    for i in range(300):
        ring.append([2990.0 - i * 10, 2990.0])
    for i in range(300):
        ring.append([0.0, 2990.0 - i * 10])
    simplified = b3d.simplify_ring(ring)
    assert len(simplified) <= b3d.MAX_OUTLINE_POINTS
    assert b3d.bbox_of([simplified]) == [0.0, 0.0, 2990.0, 2990.0]


# ------------------------------------------------------------------ этаж


def test_floor_takes_slab_outline_and_heights() -> None:
    floor = floor_of(raw_document(), raw_extras())
    assert floor.outline_source == "slab"
    assert floor.outline == [[0.0, 0.0], [6000.0, 0.0], [6000.0, 4000.0], [0.0, 4000.0]]
    assert (floor.elevation_known, floor.base_z_mm) == (True, BASE)
    assert (floor.floor_height_mm, floor.floor_height_known) == (3000, True)
    assert (floor.slab_thickness_mm, floor.slab_thickness_known) == (200, True)
    assert floor.bbox == [0.0, 0.0, 6000.0, 4000.0]


def test_floor_without_slab_uses_wall_bbox_rectangle() -> None:
    floor = floor_of(raw_document(), {"slab": None, "slab_holes": [], "openings": []})
    assert floor.outline_source == "bbox"
    assert floor.outline == [[0.0, 0.0], [5000.0, 0.0], [5000.0, 200.0], [0.0, 200.0]]


def test_frame_partition_matches_detail_and_extends_bounds_without_a_slab() -> None:
    raw = document_with_partition()
    props = {PARTITION_ID: (CadConstructionProps(height_override_mm=2500), True)}
    ref = dataclasses.replace(sheet(), wall_inputs=b3d.wall_heights.WallInputs(props, (), None, ()))
    floor = b3d._sheet_floor(ref, raw, None, None, True).floor
    assert floor is not None and floor.walls is not None
    detail = build_with_partition(props)
    assert [w.id for w in floor.walls] == [w.construction_key for w in detail.walls]
    partition = floor.walls[-1]
    assert partition.kind == "frame_partition" and not partition.height_pending
    assert partition.top_mm == detail.walls[-1].z_top_mm == BASE + 2500
    assert partition.shell == detail.walls[-1].shell
    light = floor_of(raw, None)
    assert light.walls is None and light.outline == floor.outline
    assert light.bbox == floor.bbox == [0.0, 0.0, 5000.0, 3100.0]


def test_outdated_walls_file_also_falls_back_to_bbox() -> None:
    assert floor_of(raw_document(), None).outline_source == "bbox"


def test_empty_sheet_without_slab_and_walls_is_rejected() -> None:
    raw = raw_document()
    raw["constructions"] = []
    with pytest.raises(ValueError, match="нет ни плиты"):
        floor_of(raw, None)


def test_unknown_heights_use_drawing_defaults_and_are_flagged() -> None:
    raw = raw_document(floor_elevation_mm=None, floor_height_mm=None, slab_thickness_mm=None)
    document = WallsDocument.model_validate(raw)
    floor, warnings = b3d.build_floor(
        sheet(), document, WallsFloorExtras.model_validate(raw_extras()), None
    )
    assert (floor.elevation_known, floor.base_z_mm) == (False, 0)
    assert (floor.floor_height_mm, floor.floor_height_known) == (3000, False)
    assert (floor.slab_thickness_mm, floor.slab_thickness_known) == (200, False)
    assert {w.code for w in warnings} == {"floor_height_default", "slab_thickness_default"}


def test_overrides_and_project_slab_follow_effective_levels() -> None:
    document = WallsDocument.model_validate(raw_document())
    extras = WallsFloorExtras.model_validate(raw_extras())
    floor, _ = b3d.build_floor(sheet(), document, extras, ProjectSlab(250, "АР1.1 л. 45"))
    assert floor.slab_thickness_mm == 250
    levels = CadSheetLevelsRead(
        floor_height_mm=3300, slab_thickness_mm=300, door_height_mm=None, floor_elevation_mm=9000
    )
    floor, _ = b3d.build_floor(sheet(overrides=levels), document, extras, ProjectSlab(250, None))
    assert (floor.floor_height_mm, floor.slab_thickness_mm, floor.base_z_mm) == (3300, 300, 9000)


def test_floor_base_is_the_slab_top_of_walls_json_v19_and_old_files_keep_the_sheet_elevation() -> (
    None
):
    new = floor_of(
        raw_document(floor_elevation_mm=50900, slab_top_elevation_mm=50800, floor_finish_mm=100),
        raw_extras(),
    )
    assert (new.elevation_known, new.base_z_mm, new.floor_z_mm) == (True, 50800, 50900)
    old = floor_of(raw_document(), raw_extras())
    assert (old.base_z_mm, old.floor_z_mm) == (BASE, BASE)
    # Ручная отметка этажа - чистый пол: верх плиты ниже на пирог файла.
    document = WallsDocument.model_validate(
        raw_document(floor_elevation_mm=50900, slab_top_elevation_mm=50800)
    )
    levels = CadSheetLevelsRead(
        floor_height_mm=None, slab_thickness_mm=None, door_height_mm=None, floor_elevation_mm=9000
    )
    floor, _ = b3d.build_floor(
        sheet(overrides=levels), document, WallsFloorExtras.model_validate(raw_extras()), None
    )
    assert (floor.base_z_mm, floor.floor_z_mm) == (8900, 9000)


def test_floors_stack_on_the_slab_top_base() -> None:
    def make(elevation: int, slab_top: int, order: int) -> CadBuilding3dFloorRead:
        raw = raw_document(
            floor_elevation_mm=elevation, slab_top_elevation_mm=slab_top, floor_height_mm=3300
        )
        floor, _ = b3d.build_floor(
            sheet(order=(0.0, 0.0, order, 1)),
            WallsDocument.model_validate(raw),
            WallsFloorExtras.model_validate(raw_extras()),
            None,
        )
        return floor

    upper, lower = make(54200, 54100, 1), make(50900, 50800, 0)
    ordered = b3d.sort_floors([(upper, (0.0, 0.0, 1, 1)), (lower, (0.0, 0.0, 0, 1))])
    assert [f.base_z_mm for f in ordered] == [50800, 54100]
    # Верх стен нижнего этажа (база + высота этажа - плита) = низ плиты верхнего (база - 200 + ...).
    assert lower.base_z_mm + lower.floor_height_mm - lower.slab_thickness_mm == 53900
    assert upper.base_z_mm - upper.slab_thickness_mm == 53900


def test_floors_are_sorted_known_by_elevation_then_unknown_by_order() -> None:
    def make(elevation: int | None, order: tuple[float, float, int, int]) -> Any:
        raw = raw_document(**({} if elevation is not None else {"floor_elevation_mm": None}))
        if elevation is not None:
            raw["heights"] = heights(floor_elevation_mm=elevation)
        document = WallsDocument.model_validate(raw)
        floor, _ = b3d.build_floor(
            sheet(order=order), document, WallsFloorExtras.model_validate(raw_extras()), None
        )
        return floor, order

    items = [
        make(None, (0.0, 0.0, 5, 1)),
        make(9000, (0.0, 0.0, 2, 1)),
        make(None, (0.0, 0.0, 3, 1)),
        make(3000, (0.0, 0.0, 4, 1)),
    ]
    ordered = b3d.sort_floors(items)
    assert [(f.elevation_known, f.base_z_mm) for f in ordered] == [
        (True, 3000),
        (True, 9000),
        (False, 0),
        (False, 0),
    ]
    assert [f.page_index for f in ordered] == [4, 2, 3, 5]


def test_floor_label_is_floor_title_when_plan_title_is_known() -> None:
    title = {"corps": "9", "section": "3", "floors": [14], "text": "План 14 этажа"}
    with_title = floor_of(raw_document(title=title), None)
    assert with_title.label == "К9 · С3 · 14 эт."
    assert floor_of(raw_document(), None).label == "АР · лист 1"


# ------------------------------------------------------------------ здания и совмещение по осям

# Кадр: начало в (100, 500) pt, 2 мм на точку.
FRAME = CadFrameRead(
    confirmed=True, reason=None, units="mm", origin_pt=(100.0, 500.0), mm_per_pdf_point=2.0
)
REF_X = {"3.1": 1000.0, "3.2": 5000.0, "3.3": 9000.0}
REF_Y = {"А": 2000.0, "Б": 4000.0}


def axes_block(
    vertical: dict[str, float], horizontal: dict[str, float], frame: CadFrameRead = FRAME
) -> dict[str, Any]:
    """Блок `axes` walls.json: координаты мм DXF переводятся в pt по кадру."""
    assert frame.origin_pt is not None and frame.mm_per_pdf_point is not None
    ox, oy = frame.origin_pt
    s = frame.mm_per_pdf_point
    items = [
        {"label": k, "orient": "vertical", "pos_pt": ox + v / s, "bubbles_pt": []}
        for k, v in vertical.items()
    ] + [
        {"label": k, "orient": "horizontal", "pos_pt": oy - v / s, "bubbles_pt": []}
        for k, v in horizontal.items()
    ]
    return {
        "status": "found",
        "message": None,
        "diameter_pt": 12.0,
        "items": items,
        "conflicts": [],
        "rejected": 0,
    }


def built(
    *,
    corps: str | None = "9",
    section: str | None = "3",
    elevation: int | None = BASE,
    order: int = 0,
    axes: dict[str, Any] | None = None,
    frame: CadFrameRead = FRAME,
    shift: tuple[float, float] = (0.0, 0.0),
    include_walls: bool = False,
) -> b3d.BuiltFloor:
    """Этаж из walls.json с заголовком плана и (необязательно) осями; `shift` сдвигает DXF.

    `elevation=None` - отметка этажа не определена.
    """
    title = {"corps": corps, "section": section, "floors": [1], "text": None}
    raw = raw_document(title=title, floor_elevation_mm=elevation)
    raw["heights"] = heights(title=title, floor_elevation_mm=elevation)
    if axes is not None:
        raw["axes"] = axes
    extras = raw_extras()
    dx, dy = shift
    extras["slab"]["shell"] = [[x + dx, y + dy] for x, y in extras["slab"]["shell"]]
    for construction in raw["constructions"]:
        shell = construction["polygon"]["shell"]
        construction["polygon"] = {
            "shell": [[x + dx, y + dy] for x, y in shell],
            "holes": [],
        }
    document = WallsDocument.model_validate(raw)
    floor, _ = b3d.build_floor(
        sheet(order=(0.0, 0.0, order, 1)),
        document,
        WallsFloorExtras.model_validate(extras),
        None,
        include_walls=include_walls,
    )
    return b3d.BuiltFloor(floor, (0.0, 0.0, order, 1), b3d.axes_in_mm(raw, frame))


def ref_axes() -> dict[str, Any]:
    return axes_block(REF_X, REF_Y)


def test_group_key_and_label_come_from_corps_and_section() -> None:
    assert b3d.group_of("9", "3") == ("k9-s3", "Корп. 9 · сек. 3")
    assert b3d.group_of(" 9 ", None) == ("k9", "Корп. 9")
    assert b3d.group_of(None, "3") == ("s3", "Корпус не указан · сек. 3")
    assert b3d.group_of(None, None) == ("none", "Корпус не указан")
    assert b3d.group_of("", "  ") == ("none", "Корпус не указан")


def test_floors_are_grouped_and_groups_sorted_naturally() -> None:
    items = [
        built(corps="10", section=None, axes=ref_axes()),
        built(corps="2", section="1", axes=ref_axes(), order=1),
        built(corps="2", section="1", elevation=BASE + 3000, axes=ref_axes(), order=2),
        built(corps=None, section=None, order=3),
    ]
    floors = b3d.align_floors(items)
    assert [f.group_key for f in floors] == ["k10", "k2-s1", "k2-s1", "none"]
    groups = b3d.build_groups(floors)
    assert [(g.key, g.label, g.floor_count, g.aligned_count) for g in groups] == [
        ("k2-s1", "Корп. 2 · сек. 1", 2, 2),
        ("k10", "Корп. 10", 1, 1),
        ("none", "Корпус не указан", 1, 0),
    ]


def test_second_floor_is_aligned_by_common_axes_and_geometry_is_shifted() -> None:
    reference = built(axes=ref_axes())
    moved = built(
        elevation=BASE + 3000,
        order=1,
        axes=axes_block(
            {k: v + 1234.0 for k, v in REF_X.items()}, {k: v - 567.0 for k, v in REF_Y.items()}
        ),
        shift=(1234.0, -567.0),
    )
    ref_floor, floor = b3d.align_floors([reference, moved])
    assert (ref_floor.alignment, ref_floor.offset_mm) == ("reference", (0.0, 0.0))
    assert floor.alignment == "axes" and floor.alignment_message is None
    assert floor.offset_mm == pytest.approx((-1234.0, 567.0))
    assert floor.alignment_axes == [
        "3.1 (верт.)",
        "3.2 (верт.)",
        "3.3 (верт.)",
        "А (гор.)",
        "Б (гор.)",
    ]
    assert floor.bbox == pytest.approx(ref_floor.bbox)
    assert [p for xy in floor.outline for p in xy] == pytest.approx(
        [p for xy in ref_floor.outline for p in xy]
    )


def turn(x: float, y: float, deg: int) -> tuple[float, float]:
    """Поворот точки на `deg` (кратно 90) градусов против часовой вокруг начала."""
    return ((x, y), (-y, x), (-x, -y), (y, -x))[(deg // 90) % 4]


def turned_view(
    reference: b3d.BuiltFloor,
    deg: int,
    shift: tuple[int, int],
    *,
    skew: float = 0.0,
    include_walls: bool = False,
) -> b3d.BuiltFloor:
    """Лист того же этажа, нарисованный повёрнутым: вид = R(-deg) · эталон + shift.

    Оси вида считаются от осей эталона тем же преобразованием; `skew` смещает одну подпись.
    """
    sx, sy = shift

    def to_view(x: float, y: float) -> tuple[float, float]:
        tx, ty = turn(x, y, -deg)
        return tx + sx, ty + sy

    vertical: dict[str, float] = {}
    horizontal: dict[str, float] = {}
    for label, c in REF_X.items():
        px, py = to_view(c, 0.0)
        dx, dy = turn(0.0, 1.0, -deg)
        if abs(dx) > 0.5:
            horizontal[label] = py + (skew if label == "3.1" else 0.0)
        else:
            vertical[label] = px + (skew if label == "3.1" else 0.0)
    for label, c in REF_Y.items():
        px, py = to_view(0.0, c)
        dx, dy = turn(1.0, 0.0, -deg)
        if abs(dy) > 0.5:
            vertical[label] = px
        else:
            horizontal[label] = py
    item = built(elevation=BASE + 3000, order=1, axes=axes_block(vertical, horizontal))
    ref_floor = reference.floor
    box = ref_floor.bbox
    assert box is not None
    corners = [to_view(x, y) for x in (box[0], box[2]) for y in (box[1], box[3])]
    walls = (
        None
        if ref_floor.walls is None
        else [
            w.model_copy(update={"shell": [[round(v) for v in to_view(x, y)] for x, y in w.shell]})
            for w in ref_floor.walls
        ]
    )
    view_floor = item.floor.model_copy(
        update={
            "outline": [list(to_view(x, y)) for x, y in ref_floor.outline],
            "bbox": [
                min(c[0] for c in corners),
                min(c[1] for c in corners),
                max(c[0] for c in corners),
                max(c[1] for c in corners),
            ],
            "walls": walls,
        }
    )
    return b3d.BuiltFloor(view_floor, item.order, item.axes)


@pytest.mark.parametrize("deg", [90, 180, 270])
def test_floor_drawn_turned_is_aligned_with_rotation_and_points_match_reference(deg: int) -> None:
    reference = built(axes=ref_axes(), include_walls=True)
    moved = turned_view(reference, deg, (1500, -700), include_walls=True)
    ref_floor, floor = b3d.align_floors([reference, moved])
    assert floor.alignment == "axes" and floor.alignment_message is None
    assert floor.rotation_deg == pytest.approx(float(deg))
    assert floor.alignment_axes == [
        "3.1 (верт.)",
        "3.2 (верт.)",
        "3.3 (верт.)",
        "А (гор.)",
        "Б (гор.)",
    ]
    # Качество совмещения считается после поворота: оси сошлись точно.
    assert floor.alignment_rms_mm == 0.0 and floor.alignment_max_mm == 0.0
    assert floor.alignment_axes_common == 5
    assert [p for xy in floor.outline for p in xy] == pytest.approx(
        [p for xy in ref_floor.outline for p in xy], abs=1e-6
    )
    assert floor.bbox == pytest.approx(ref_floor.bbox, abs=1e-6)
    assert ref_floor.walls is not None and floor.walls is not None
    assert [w.shell for w in floor.walls] == [w.shell for w in ref_floor.walls]
    # Преобразование вида: p = R(rotation_deg) · p_вида + offset_mm.
    view_floor = moved.floor
    ox, oy = floor.offset_mm
    for (vx, vy), (px, py) in zip(view_floor.outline, floor.outline, strict=True):
        rx, ry = turn(vx, vy, deg)
        assert (rx + ox, ry + oy) == pytest.approx((px, py), abs=1e-6)


def test_turned_floor_quality_counts_the_axis_that_disagrees_after_rotation() -> None:
    reference = built(axes=ref_axes())
    moved = turned_view(reference, 90, (0, 0), skew=30.0)
    _ref, floor = b3d.align_floors([reference, moved])
    assert floor.alignment == "axes" and floor.rotation_deg == pytest.approx(90.0)
    assert floor.alignment_rms_mm is not None and floor.alignment_rms_mm > 0
    assert floor.alignment_max_mm is not None and floor.alignment_max_mm <= 30.0


def test_floor_without_turn_keeps_zero_rotation() -> None:
    reference = built(axes=ref_axes())
    moved = built(elevation=BASE + 3000, order=1, axes=ref_axes())
    ref_floor, floor = b3d.align_floors([reference, moved])
    assert (ref_floor.rotation_deg, floor.rotation_deg) == (0.0, 0.0)


def test_turned_axes_with_too_few_common_labels_do_not_turn_the_floor() -> None:
    """Две общие марки - не повод повернуть этаж: он остаётся несовмещённым."""
    reference = built(axes=ref_axes())
    only_two = built(
        elevation=BASE + 3000,
        order=1,
        axes=axes_block({"А": 1000.0, "Б": 2000.0}, {"3.1": 100.0, "3.2": 4100.0}),
    )
    _ref, floor = b3d.align_floors([reference, only_two])
    assert floor.alignment == "none" and floor.rotation_deg == 0.0


def test_group_placement_composes_with_the_floor_turn() -> None:
    reference = built(axes=ref_axes())
    moved = turned_view(reference, 90, (1500, -700))
    _ref, floor = b3d.align_floors([reference, moved])
    placement = b3d.GroupPlacement("cores", (1000.0, 2000.0), (), None, None, "k9-s3", 90.0)
    (site_floor,) = b3d.apply_placements([floor], {floor.group_key: placement})
    assert site_floor.rotation_deg == pytest.approx(180.0)
    # p_объекта = R(90) · p_группы + (1000, 2000) = R(180) · p_вида + offset.
    ox, oy = site_floor.offset_mm
    for (vx, vy), (px, py) in zip(moved.floor.outline, site_floor.outline, strict=True):
        rx, ry = turn(vx, vy, 180)
        assert (rx + ox, ry + oy) == pytest.approx((px, py), abs=1e-6)


def test_reference_is_the_lowest_floor_with_axes_in_both_directions() -> None:
    low_no_axes = built(elevation=BASE, order=0)
    low_axes = built(elevation=BASE + 3000, order=1, axes=ref_axes())
    high_axes = built(elevation=BASE + 6000, order=2, axes=ref_axes())
    floors = b3d.align_floors([low_no_axes, high_axes, low_axes])
    assert [f.alignment for f in floors] == ["none", "axes", "reference"]
    assert floors[0].alignment_message == "оси не распознаны: пересчитайте конструкции листа"


def test_reference_is_the_floor_sharing_most_axes_not_the_lowest_parking() -> None:
    # Подземный этаж с другой сеткой: общая с остальными только ось «А».
    parking = built(
        elevation=BASE - 3000,
        order=0,
        axes=axes_block({"П1": 1000.0, "П2": 2000.0}, {"А": REF_Y["А"], "П3": 9000.0}),
    )
    first = built(elevation=BASE, order=1, axes=ref_axes())
    second = built(elevation=BASE + 3000, order=2, axes=ref_axes())
    floors = b3d.align_floors([parking, first, second])
    # Эталон - самый нижний из двух верхних (ничья по числу общих осей), подземный не совмещён.
    assert [f.alignment for f in floors] == ["none", "reference", "axes"]
    assert floors[0].alignment_message is not None
    assert floors[2].alignment_axes == [
        "3.1 (верт.)",
        "3.2 (верт.)",
        "3.3 (верт.)",
        "А (гор.)",
        "Б (гор.)",
    ]


def test_reference_tie_by_shared_axes_keeps_the_lowest_floor() -> None:
    low = built(elevation=BASE, order=0, axes=ref_axes())
    high = built(elevation=BASE + 3000, order=1, axes=ref_axes())
    assert [f.alignment for f in b3d.align_floors([high, low])] == ["axes", "reference"]


def test_single_floor_group_is_reference_only_with_axes() -> None:
    (with_axes,) = b3d.align_floors([built(axes=ref_axes())])
    assert with_axes.alignment == "reference"
    (without,) = b3d.align_floors([built()])
    assert (without.alignment, without.offset_mm) == ("none", (0.0, 0.0))
    assert without.alignment_message is not None


def test_floors_of_different_groups_do_not_align_to_each_other() -> None:
    a = built(corps="9", axes=ref_axes())
    b = built(corps="8", axes=axes_block({"X": 1.0}, {"Y": 2.0}), order=1)
    fa, fb = b3d.align_floors([a, b])
    assert (fa.alignment, fb.alignment) == ("reference", "reference")


def test_partial_axes_floor_falls_back_to_bbox_center_of_reference() -> None:
    reference = built(axes=ref_axes())
    partial = built(
        elevation=BASE + 3000,
        order=1,
        axes=axes_block(REF_X, {}),
        shift=(20000.0, 5000.0),
    )
    assert partial.axes.message is not None and "только вертикальные" in partial.axes.message
    _ref, floor = b3d.align_floors([reference, partial])
    assert floor.alignment == "none" and floor.alignment_axes == []
    assert floor.alignment_message is not None and "только вертикальные" in floor.alignment_message
    assert floor.offset_mm == pytest.approx((-20000.0, -5000.0))
    assert floor.bbox == pytest.approx([0.0, 0.0, 6000.0, 4000.0])


def test_no_common_axes_in_one_direction_is_not_aligned() -> None:
    reference = built(axes=ref_axes())
    other = built(elevation=BASE + 3000, order=1, axes=axes_block(REF_X, {"В": 1000.0}))
    _ref, floor = b3d.align_floors([reference, other])
    assert floor.alignment == "none"
    assert floor.alignment_message == "нет общих горизонтальных осей с эталонным этажом"


def test_one_shifted_bubble_is_outvoted_by_agreeing_axes() -> None:
    reference = built(axes=ref_axes())
    # Кружок 3.3 на выноске сдвинут на 400 мм от сдвига остальных (100 мм): совмещение по 3.1, 3.2.
    skewed = {"3.1": 1100.0, "3.2": 5100.0, "3.3": 9500.0}
    other = built(elevation=BASE + 3000, order=1, axes=axes_block(skewed, REF_Y))
    _ref, floor = b3d.align_floors([reference, other])
    assert floor.alignment == "axes"
    assert floor.alignment_axes == ["3.1 (верт.)", "3.2 (верт.)", "А (гор.)", "Б (гор.)"]
    assert floor.offset_mm == pytest.approx((-100.0, 0.0))


def test_ambiguous_axes_are_not_aligned_and_named() -> None:
    reference = built(axes=axes_block({**REF_X, "3.4": 13000.0}, REF_Y))
    # Две марки дают сдвиг 100 мм, две другие - 600 мм: неоднозначность, а не выноска.
    split = {"3.1": 1100.0, "3.2": 5100.0, "3.3": 9600.0, "3.4": 13600.0}
    other = built(elevation=BASE + 3000, order=1, axes=axes_block(split, REF_Y))
    _ref, floor = b3d.align_floors([reference, other])
    assert floor.alignment == "none"
    assert floor.alignment_message == "вертикальных оси расходятся с эталоном: 3.1, 3.2, 3.3, 3.4"


def test_single_common_labels_with_far_shift_do_not_overlap_reference() -> None:
    reference = built(axes=ref_axes())
    # Одноимённые метки 3.1 и «А» - на деле другие оси: сдвиг уводит этаж далеко от эталона.
    other = built(
        elevation=BASE + 3000,
        order=1,
        axes=axes_block({"3.1": 1000.0 + 50000.0}, {"А": 2000.0 + 30000.0}),
    )
    _ref, floor = b3d.align_floors([reference, other])
    assert floor.alignment == "none" and floor.alignment_axes == []
    assert floor.alignment_message is not None
    assert "не перекрывает" in floor.alignment_message
    assert "3.1 (верт.), А (гор.)" in floor.alignment_message
    assert floor.bbox == pytest.approx([0.0, 0.0, 6000.0, 4000.0])


SINGLE_REF_X = {"1": 1000.0, "2": 5000.0, "11": 9000.0}


def test_single_common_vertical_mark_with_far_shift_falls_back_to_no_alignment() -> None:
    reference = built(axes=axes_block(SINGLE_REF_X, REF_Y))
    # Общая только «11» (на этаже ошибочно прочитана вместо «7»): сдвиг 3540 мм даёт перекрытие
    # 41 % (габариты этажей одинаковы): больше MIN_ALIGN_OVERLAP, меньше порога единственной марки.
    other = built(
        elevation=BASE + 3000,
        order=1,
        axes=axes_block({"5": 1000.0, "11": 9000.0 - 3540.0}, REF_Y),
    )
    _ref, floor = b3d.align_floors([reference, other])
    assert floor.alignment == "none" and floor.alignment_axes == []
    assert floor.alignment_message is not None
    assert "единственная общая ось" in floor.alignment_message
    assert "11 (верт.)" in floor.alignment_message and "41%" in floor.alignment_message
    assert floor.offset_mm == pytest.approx((0.0, 0.0), abs=1.0)
    assert floor.bbox == pytest.approx([0.0, 0.0, 6000.0, 4000.0])


def test_single_common_vertical_mark_is_accepted_when_footprints_match_after_shift() -> None:
    reference = built(axes=axes_block(SINGLE_REF_X, REF_Y))
    other = built(
        elevation=BASE + 3000,
        order=1,
        axes=axes_block({"5": 1000.0, "11": 9000.0 - 600.0}, REF_Y),
    )
    _ref, floor = b3d.align_floors([reference, other])
    assert floor.alignment == "axes" and floor.alignment_message is None
    assert floor.alignment_axes == ["11 (верт.)", "А (гор.)", "Б (гор.)"]
    assert floor.offset_mm == pytest.approx((600.0, 0.0))


def test_two_agreeing_marks_are_accepted_regardless_of_single_axis_threshold() -> None:
    reference = built(axes=axes_block(SINGLE_REF_X, REF_Y))
    other = built(
        elevation=BASE + 3000,
        order=1,
        axes=axes_block({"1": 1000.0 - 3540.0, "2": 5000.0 - 3540.0}, REF_Y),
    )
    _ref, floor = b3d.align_floors([reference, other])
    assert floor.alignment == "axes"
    assert floor.alignment_axes == ["1 (верт.)", "2 (верт.)", "А (гор.)", "Б (гор.)"]
    assert floor.offset_mm == pytest.approx((3540.0, 0.0))


def test_overlap_share_is_zero_for_degenerate_or_disjoint_boxes() -> None:
    assert b3d._overlap_share([0, 0, 0, 10], [0, 0, 10, 10]) == 0.0
    assert b3d._overlap_share([0, 0, 10, 10], [20, 0, 30, 10]) == 0.0
    assert b3d._overlap_share([0, 0, 10, 10], [5, 0, 15, 10]) == pytest.approx(0.5)


def test_axes_within_tolerance_are_aligned_by_median() -> None:
    reference = built(axes=ref_axes())
    close = {"3.1": 1100.0, "3.2": 5100.0, "3.3": 9000.0 + b3d.AXIS_TOLERANCE_MM - 10.0 + 100.0}
    other = built(elevation=BASE + 3000, order=1, axes=axes_block(close, REF_Y))
    _ref, floor = b3d.align_floors([reference, other])
    assert floor.alignment == "axes"
    assert floor.offset_mm[0] == pytest.approx(-100.0)
    assert floor.offset_mm[1] == pytest.approx(0.0)


def test_old_walls_without_axes_block_is_marked_for_recalculation() -> None:
    axes = b3d.axes_in_mm(raw_document(), FRAME)
    assert not axes.usable
    assert axes.message == "оси не распознаны: пересчитайте конструкции листа"
    reference, old = built(axes=ref_axes()), built(elevation=BASE + 3000, order=1)
    _ref, floor = b3d.align_floors([reference, old])
    assert floor.alignment == "none"
    assert floor.alignment_message == axes.message


def test_group_without_reference_keeps_floors_in_place_with_group_message() -> None:
    floors = b3d.align_floors([built(), built(elevation=BASE + 3000, order=1)])
    assert [f.alignment for f in floors] == ["none", "none"]
    assert all(f.offset_mm == (0.0, 0.0) for f in floors)
    assert all(
        f.alignment_message is not None
        and f.alignment_message.startswith("в группе нет этажа с осями в обоих направлениях")
        for f in floors
    )


def test_unconfirmed_frame_makes_axes_unusable_with_frame_reason() -> None:
    frame = CadFrameRead(
        confirmed=False,
        reason="Масштаб не подтверждён размерной проверкой: кадр координат не установлен.",
        units=None,
        origin_pt=None,
        mm_per_pdf_point=None,
    )
    axes = b3d.axes_in_mm({"axes": ref_axes()}, frame)
    assert not axes.usable and axes.message == frame.reason
    (floor,) = b3d.align_floors([built(axes=ref_axes(), frame=frame)])
    assert floor.alignment == "none" and str(frame.reason) in (floor.alignment_message or "")


def test_axes_block_with_status_missing_reports_its_message() -> None:
    block = {"status": "missing", "message": "оси не найдены на листе", "items": []}
    axes = b3d.axes_in_mm({"axes": block}, FRAME)
    assert not axes.usable and axes.message == "оси не найдены на листе"


def test_duplicate_label_with_far_positions_is_dropped() -> None:
    block = axes_block({"3.1": 1000.0}, {"А": 2000.0})
    block["items"].append({"label": "3.1", "orient": "vertical", "pos_pt": 9999.0})
    axes = b3d.axes_in_mm({"axes": block}, FRAME)
    assert "3.1" not in axes.vertical and axes.message is not None


# ------------------------------------------------------------------ контуры конструкций


def floor_with_walls(raw: dict[str, Any], *, include: bool = True) -> CadBuilding3dFloorRead:
    floor, _warnings = b3d.build_floor(
        sheet(),
        WallsDocument.model_validate(raw),
        WallsFloorExtras.model_validate(raw_extras()),
        None,
        include_walls=include,
    )
    return floor


def test_walls_are_not_requested_by_default() -> None:
    assert floor_with_walls(raw_document(), include=False).walls is None
    assert floor_of(raw_document(), raw_extras()).walls is None


def test_walls_carry_kind_and_integer_open_rings() -> None:
    raw = raw_document()
    raw["constructions"][0]["polygon"]["shell"] = [
        [0.4, 0.0],
        [5000.0, 0.0],
        [5000.0, 0.0],
        [5000.0, 200.6],
        [0.4, 200.6],
        [0.4, 0.0],
    ]
    walls = floor_with_walls(raw).walls
    assert walls is not None
    assert [w.kind for w in walls] == ["masonry", "monolith_pylon"]
    assert walls[0].shell == [[0, 0], [5000, 0], [5000, 201], [0, 201]]
    assert all(isinstance(v, int) for w in walls for p in w.shell for v in p)


def test_walls_keep_construction_ids_from_walls_json() -> None:
    raw = raw_document()
    walls = floor_with_walls(raw).walls
    assert walls is not None
    assert [w.id for w in walls] == [c["id"] for c in raw["constructions"]]


def test_floor_slab_and_degenerate_rings_are_not_walls() -> None:
    raw = raw_document()
    slab = {**raw["constructions"][0], "id": "cccccccccccc", "kind": "floor_slab"}
    thin = {**raw["constructions"][0], "id": "dddddddddddd"}
    thin["polygon"] = {"shell": [[0.0, 0.0], [0.2, 0.1], [0.3, 0.2]], "holes": []}
    raw["constructions"] = [*raw["constructions"], slab, thin]
    walls = floor_with_walls(raw).walls
    assert walls is not None
    assert [w.kind for w in walls] == ["masonry", "monolith_pylon"]


def test_wall_hole_follows_shift_turn_and_lift() -> None:
    raw = raw_document()
    hole = [[10.0, 10.0], [20.0, 10.0], [20.0, 20.0], [10.0, 10.0]]
    raw["constructions"][0]["polygon"]["holes"] = [hole]
    floor = floor_with_walls(raw)
    shifted = b3d._shifted(floor, 100.0, -50.0)
    turned = b3d._rotated(floor, 90.0, 0.0, 0.0)
    lifted = assembly._lifted(floor, 3000)
    assert floor.walls and shifted.walls and turned.walls and lifted.walls
    assert floor.walls[0].holes == lifted.walls[0].holes == [[[10, 10], [20, 10], [20, 20]]]
    assert shifted.walls[0].holes == [[[110, -40], [120, -40], [120, -30]]]
    assert turned.walls[0].holes == [[[-10, 10], [-10, 20], [-20, 20]]]


def test_wall_with_many_points_is_simplified_to_the_limit() -> None:
    raw = raw_document()
    raw["constructions"][0]["polygon"]["shell"] = circle(3000)
    walls = floor_with_walls(raw).walls
    assert walls is not None
    assert 3 <= len(walls[0].shell) <= b3d.MAX_WALL_POINTS


def test_walls_over_limit_are_cut_with_warning() -> None:
    raw = raw_document()
    raw["constructions"] = [
        {**raw["constructions"][0], "id": f"{i:012d}"} for i in range(b3d.MAX_WALLS_PER_FLOOR + 5)
    ]
    floor, warnings = b3d.build_floor(
        sheet(),
        WallsDocument.model_validate(raw),
        WallsFloorExtras.model_validate(raw_extras()),
        None,
        include_walls=True,
    )
    assert floor.walls is not None and len(floor.walls) == b3d.MAX_WALLS_PER_FLOOR
    assert [w.code for w in warnings] == ["walls_truncated"]


def test_walls_are_shifted_by_the_same_offset_as_outline() -> None:
    reference = built(axes=ref_axes(), include_walls=True)
    moved = built(
        elevation=BASE + 3000,
        order=1,
        axes=axes_block(
            {k: v + 1234.0 for k, v in REF_X.items()}, {k: v - 567.25 for k, v in REF_Y.items()}
        ),
        shift=(1234.0, -567.25),
        include_walls=True,
    )
    ref_floor, floor = b3d.align_floors([reference, moved])
    assert ref_floor.walls is not None and floor.walls is not None
    assert floor.offset_mm == pytest.approx((-1234.0, 567.25))
    assert [w.shell for w in floor.walls] == [w.shell for w in ref_floor.walls]
    # Сдвиг этажа не теряет идентификаторы конструкций.
    assert [w.id for w in floor.walls] == [w.id for w in ref_floor.walls]
    assert all(isinstance(v, int) for w in floor.walls for p in w.shell for v in p)


def test_fallback_shift_also_moves_walls_and_keeps_none_when_not_requested() -> None:
    reference = built(axes=ref_axes(), include_walls=True)
    partial = built(elevation=BASE + 3000, order=1, shift=(100.0, 0.0), include_walls=True)
    plain = built(elevation=BASE + 3000, order=1, shift=(100.0, 0.0))
    ref_floor, floor = b3d.align_floors([reference, partial])
    _ref, bare = b3d.align_floors([reference, plain])
    assert bare.walls is None
    assert ref_floor.walls is not None and floor.walls is not None
    assert floor.offset_mm == pytest.approx((-100.0, 0.0))
    assert [w.shell for w in floor.walls] == [w.shell for w in ref_floor.walls]


# ------------------------------------------------------------------ здания на объекте


def section_axes(
    prefix: str, dx: float = 0.0, dy: float = 0.0
) -> tuple[dict[str, float], dict[str, float]]:
    """Оси секции с номером в марке («1.1», «1.А»), сдвинутые на (dx, dy) мм."""
    return (
        {f"{prefix}.1": 1000.0 + dx, f"{prefix}.2": 5000.0 + dx},
        {f"{prefix}.А": 1000.0 + dy, f"{prefix}.Б": 3000.0 + dy},
    )


def parking_with_sections() -> list[b3d.BuiltFloor]:
    """Паркинг с осями двух секций и своими осями; секции - каждая в своей системе."""
    v1, h1 = section_axes("1", 20000.0, 10000.0)
    v2, h2 = section_axes("2", 40000.0, -5000.0)
    parking = built(
        corps=None,
        section=None,
        elevation=BASE - 4000,
        axes=axes_block({**v1, **v2, "П1": 0.0}, {**h1, **h2, "ПА": 0.0}),
    )
    first = built(corps="1", section=None, order=1, axes=axes_block(*section_axes("1")))
    second = built(corps="2", section=None, order=2, axes=axes_block(*section_axes("2")))
    return [first, second, parking]


def placed(
    items: list[b3d.BuiltFloor],
) -> tuple[dict[str, b3d.GroupPlacement], list[CadBuilding3dFloorRead]]:
    aligned = b3d.align_floors(items)
    placements = b3d.place_site(items, aligned)
    return placements, b3d.apply_placements(aligned, placements)


def test_sections_are_placed_on_the_parking_by_section_axes() -> None:
    placements, floors = placed(parking_with_sections())
    assert placements["none"].placement == "reference"
    first, second = placements["k1"], placements["k2"]
    assert (first.placement, first.anchor_key, first.message) == ("axes", "none", None)
    assert first.offset_mm == pytest.approx((20000.0, 10000.0))
    assert first.axes == ("1.1", "1.2", "1.А", "1.Б")
    assert second.offset_mm == pytest.approx((40000.0, -5000.0))
    # Геометрия секций - в системе паркинга: сдвиг совмещения и постановки сложен.
    assert floors[0].offset_mm == pytest.approx((20000.0, 10000.0))
    assert floors[0].bbox is not None and floors[0].bbox[0] == pytest.approx(20000.0)
    assert floors[2].offset_mm == (0.0, 0.0)


def test_group_offsets_are_carried_to_groups_of_the_response() -> None:
    placements, floors = placed(parking_with_sections())
    groups = {g.key: g for g in b3d.build_groups(floors, placements)}
    assert groups["k1"].placement == "axes"
    assert groups["k1"].site_offset_mm == pytest.approx((20000.0, 10000.0))
    assert groups["k1"].placement_anchor == "none"
    assert groups["k1"].placement_axes == ["1.1", "1.2", "1.А", "1.Б"]
    assert groups["none"].placement == "reference" and groups["none"].placement_message is None


def test_section_axes_can_chain_through_a_placed_section() -> None:
    # Паркинг знает только секцию 1, секция 2 делит оси с секцией 1 (сквозная сетка).
    v1, h1 = section_axes("1", 20000.0, 10000.0)
    parking = built(corps=None, section=None, elevation=BASE - 4000, axes=axes_block(v1, h1))
    first = built(
        corps="1",
        section=None,
        order=1,
        axes=axes_block(
            {"1.1": 1000.0, "1.2": 5000.0, "1.3": 9000.0}, {"1.А": 1000.0, "1.Б": 3000.0}
        ),
    )
    second = built(
        corps="2",
        section=None,
        order=2,
        axes=axes_block({"1.3": 0.0, "2.1": 4000.0}, {"1.А": 500.0, "1.Б": 2500.0}),
    )
    placements, _ = placed([first, second, parking])
    # Опора - секция 1: у неё общие марки и с паркингом, и с секцией 2.
    assert placements["k1"].placement == "reference"
    assert placements["k2"].anchor_key == "k1" and placements["none"].anchor_key == "k1"
    k2, base = placements["k2"].offset_mm, placements["none"].offset_mm
    assert (k2[0] - base[0], k2[1] - base[1]) == pytest.approx((29000.0, 10500.0))


def test_typical_sections_with_local_axes_are_not_stacked() -> None:
    # Две типовые секции с одинаковой местной сеткой на одной отметке: марки совпали случайно.
    local = axes_block({"1": 1000.0, "2": 5000.0}, {"А": 1000.0, "Б": 3000.0})
    placements, floors = placed(
        [
            built(corps="1", section=None, axes=local),
            built(corps="2", section=None, order=1, axes=local),
        ]
    )
    assert placements["k1"].placement == "reference"
    assert placements["k2"].placement == "none"
    assert placements["k2"].message is not None and "той же отметке" in placements["k2"].message
    assert floors[1].offset_mm == (0.0, 0.0)


def test_local_axes_place_a_section_over_the_parking_on_another_level() -> None:
    parking = built(
        corps=None,
        section=None,
        elevation=BASE - 4000,
        axes=axes_block({"1": 11000.0, "2": 15000.0, "3": 19000.0}, {"А": 1000.0, "Б": 3000.0}),
    )
    section = built(
        corps="1",
        section=None,
        order=1,
        axes=axes_block({"1": 1000.0, "2": 5000.0}, {"А": 1000.0, "Б": 3000.0}),
    )
    placements, _ = placed([section, parking])
    assert placements["k1"].placement == "axes"
    assert placements["k1"].offset_mm == pytest.approx((10000.0, 0.0))


def test_one_misread_label_does_not_break_placement_but_disagreement_does() -> None:
    v1, h1 = section_axes("1", 20000.0, 10000.0)
    v1 = {**v1, "1.3": 29000.0, "1.4": 33000.0, "1.5": 99999.0}
    parking = built(corps=None, section=None, elevation=BASE - 4000, axes=axes_block(v1, h1))
    section = built(
        corps="1",
        section=None,
        order=1,
        axes=axes_block(
            {"1.1": 1000.0, "1.2": 5000.0, "1.3": 9000.0, "1.4": 13000.0, "1.5": 17000.0},
            {"1.А": 1000.0, "1.Б": 3000.0},
        ),
    )
    placements, _ = placed([section, parking])
    assert placements["k1"].placement == "axes"
    assert "1.5" not in placements["k1"].axes
    assert placements["k1"].offset_mm == pytest.approx((20000.0, 10000.0))
    # Две марки дают один сдвиг, две другие - другой общий сдвиг: неоднозначно, совпадения нет.
    wild = {**section_axes("1", 20000.0, 10000.0)[0], "1.3": 14000.0, "1.4": 18000.0}
    noisy = built(corps=None, section=None, elevation=BASE - 4000, axes=axes_block(wild, h1))
    placements, _ = placed([section, noisy])
    assert [p.placement for p in placements.values()].count("axes") == 0
    assert placements["none"].placement == "none"


def test_group_without_axes_or_single_group_placement() -> None:
    (only,) = b3d.place_groups(
        [built(axes=ref_axes())], b3d.align_floors([built(axes=ref_axes())])
    ).values()
    assert only.placement == "reference"
    items = [
        built(corps="1", section=None, axes=ref_axes()),
        built(corps="2", section=None, order=1),
    ]
    placements, _ = placed(items)
    assert placements["k1"].placement == "reference"
    assert placements["k2"].placement == "none"
    assert placements["k2"].message is not None and "осям" in placements["k2"].message


def test_unnamed_sheets_with_other_grids_become_separate_buildings() -> None:
    # Паркинг со своей сеткой и сводный план секций без отметки - оба «Корпус не указан».
    parking = built(
        corps=None,
        section=None,
        elevation=BASE - 4000,
        axes=axes_block({"01": 1000.0, "02": 9000.0}, {"0А": 1000.0, "0Б": 9000.0}),
    )
    v1, h1 = section_axes("1", 20000.0, 10000.0)
    v2, h2 = section_axes("2", 50000.0, 10000.0)
    summary = built(
        corps=None, section=None, elevation=None, order=1, axes=axes_block(v1 | v2, h1 | h2)
    )
    first = built(corps="1", section=None, order=2, axes=axes_block(*section_axes("1")))
    second = built(corps="2", section=None, order=3, axes=axes_block(*section_axes("2")))
    aligned = b3d.align_floors([parking, summary, first, second])
    keys = [floor.group_key for floor in aligned]
    assert keys[2:] == ["k1", "k2"]
    assert set(keys[:2]) == {"none", "none-2"}
    split = next(floor for floor in aligned[:2] if floor.group_key == "none-2")
    assert split.alignment == "reference"
    assert split.group_label.startswith("Корпус не указан · ")
    items = [parking, summary, first, second]
    placements = b3d.place_by_cores(items, aligned, b3d.place_groups(items, aligned))
    # План секций без отметки - связка: обе секции поставлены по маркам с номером секции.
    summary_key = keys[1]
    assert placements[summary_key].placement == "reference"
    assert placements["k1"].offset_mm == pytest.approx((20000.0, 10000.0))
    assert placements["k2"].offset_mm == pytest.approx((50000.0, 10000.0))
    # У паркинга с секциями нет общих марок - он не поставлен, с причиной.
    parking_key = keys[0]
    assert placements[parking_key].placement == "none"
    assert placements[parking_key].message is not None


def test_local_axes_without_levels_do_not_place_a_building() -> None:
    # Марки без номера секции повторяются, а без отметок наложение не проверить.
    local = axes_block({"1": 1000.0, "2": 5000.0, "3": 9000.0}, {"А": 1000.0, "Б": 3000.0})
    shifted = axes_block({"1": 3000.0, "2": 7000.0, "3": 11000.0}, {"А": 1000.0, "Б": 3000.0})
    placements, _ = placed(
        [
            built(corps="1", section=None, axes=local),
            built(corps="2", section=None, elevation=None, order=1, axes=shifted),
        ]
    )
    assert placements["k1"].placement == "reference"
    assert placements["k2"].placement == "none"
    assert placements["k2"].message is not None
    assert "без номера секции" in placements["k2"].message


# ------------------------------------------------------------------ уровни плиты (cad_walls v1.15)


def level_extras(**patch: Any) -> dict[str, Any]:
    """Кровля: основной скат на +99,300 и ниша на +91,750, парапет стены — по знаку +100,750."""
    levels: dict[str, Any] = {
        "status": "found",
        "base_mm": 99300,
        "base_source": "title",
        "zones": [
            {
                "shell": [[0, 0], [60000, 0], [60000, 40000], [0, 40000], [0, 0]],
                "holes": [[[10000, 10000], [20000, 10000], [20000, 20000], [10000, 20000]]],
                "mark_mm": 99050,
                "max_mm": 99300,
                "slab_top_mm": 99050,
                "source": "marks",
                "marks": 4,
            },
            {
                "shell": [[10000, 10000], [20000, 10000], [20000, 20000], [10000, 20000]],
                "holes": [],
                "mark_mm": 91750,
                "max_mm": 91750,
                "slab_top_mm": 91750,
                "source": "marks",
                "marks": 1,
            },
            {
                "shell": [[0, 0], [1, 0]],
                "holes": [],
                "mark_mm": 99300,
                "slab_top_mm": 99300,
                "source": "base",
            },
        ],
        "construction_tops": [{"id": "aaaaaaaaaaaa", "top_mm": 100750, "marks": 1}],
    }
    levels.update(patch)
    return {**raw_extras(), "levels": levels}


def roof_document(**patch: Any) -> dict[str, Any]:
    title = {"corps": "9", "section": "3", "floors": [], "text": "План кровли", "kind": "roof"}
    body: dict[str, Any] = {
        "floor_elevation_mm": 99300,
        "slab_top_elevation_mm": 99300,
        "floor_elevation_basis": "roof_top",
        "title": title,
    }
    body.update(patch)
    return raw_document(**body)


def test_roof_floor_has_level_zones_label_and_parapet_top() -> None:
    floor = floor_of(roof_document(), level_extras())
    assert floor.label == "К9 · С3 · кровля"
    assert (floor.kind, floor.group_key, floor.base_z_mm) == ("roof", "k9-s3", 99300)
    # Вырожденный участок (две точки) отброшен; кольца без повтора первой точки.
    assert [(z.top_mm, z.mark_mm, z.max_mm, z.source) for z in floor.levels] == [
        (99050, 99050, 99300, "marks"),
        (91750, 91750, 91750, "marks"),
    ]
    assert floor.levels[0].shell == [[0, 0], [60000, 0], [60000, 40000], [0, 40000]]
    assert floor.levels[0].holes == [
        [[10000, 10000], [20000, 10000], [20000, 20000], [10000, 20000]]
    ]
    assert floor.walls is None
    document = WallsDocument.model_validate(roof_document())
    with_walls, _ = b3d.build_floor(
        sheet(),
        document,
        WallsFloorExtras.model_validate(level_extras()),
        None,
        include_walls=True,
    )
    assert with_walls.walls is not None
    assert [w.top_mm for w in with_walls.walls] == [100750, None]


def test_manual_elevation_moves_level_zones_and_tops_together() -> None:
    document = WallsDocument.model_validate(roof_document())
    overrides = CadSheetLevelsRead(
        floor_height_mm=None, slab_thickness_mm=None, door_height_mm=None, floor_elevation_mm=99800
    )
    floor, _ = b3d.build_floor(
        sheet(overrides=overrides),
        document,
        WallsFloorExtras.model_validate(level_extras()),
        None,
        include_walls=True,
    )
    assert floor.base_z_mm == 99800
    assert [z.top_mm for z in floor.levels] == [99550, 92250]
    assert floor.walls is not None and floor.walls[0].top_mm == 101250


def test_old_walls_file_has_no_level_zones() -> None:
    floor = floor_of(raw_document(), raw_extras())
    assert (floor.levels, floor.kind) == ([], None)


def test_roof_without_slab_and_walls_takes_outline_from_level_zones() -> None:
    raw = roof_document()
    raw["constructions"] = []
    extras = level_extras()
    extras["slab"] = None
    floor = floor_of(raw, extras)
    assert floor.outline_source == "bbox"
    assert floor.outline == [[0.0, 0.0], [60000.0, 0.0], [60000.0, 40000.0], [0.0, 40000.0]]
    assert len(floor.levels) == 2


def test_shift_moves_level_zones_with_the_floor() -> None:
    floor = floor_of(roof_document(), level_extras())
    moved = b3d._shifted(floor, 100.4, -50.0)
    assert moved.levels[0].shell[0] == [100, -50]
    assert moved.levels[0].holes[0][0] == [10100, 9950]
    assert moved.levels[1].top_mm == 91750


# ------------------------------------------------------------------ постановка по ядрам


def with_cores(
    item: b3d.BuiltFloor, rings: list[list[tuple[float, float]]], bbox: list[float] | None = None
) -> b3d.BuiltFloor:
    cores = tuple(tuple((round(x), round(y)) for x, y in ring) for ring in rings)
    floor = item.floor if bbox is None else item.floor.model_copy(update={"bbox": bbox})
    return b3d.BuiltFloor(floor, item.order, item.axes, cores)


def test_building_without_common_axes_is_placed_on_the_parking_by_cores() -> None:
    """Паркинг (самый большой этаж) несёт ядро корпуса повёрнутым на 27°: корпус встаёт на него."""
    from tests.test_cad_site_cores import CORE, parking

    under = with_cores(
        built(corps=None, section=None, elevation=BASE - 5000),
        parking(),
        bbox=[0.0, 0.0, 220000.0, 180000.0],
    )
    tower = with_cores(built(corps="1", section="1", order=1), CORE)
    placements, floors = placed([under, tower])
    root = placements["k1-s1"]
    assert (root.placement, root.anchor_key, root.message) == ("cores", "none", None)
    assert root.rotation_deg == pytest.approx(27.0, abs=0.3)
    assert root.offset_mm == pytest.approx((120000.0, 45000.0), abs=300.0)
    assert root.share is not None and root.share >= 0.6
    placed_tower = next(f for f in floors if f.group_key == "k1-s1")
    assert placed_tower.rotation_deg == pytest.approx(27.0, abs=0.3)
    # Угол контура (6000, 0) DXF после поворота на 27° и сдвига.
    x, y = placed_tower.outline[1]
    expected = (
        120000 + 6000 * math.cos(math.radians(27)),
        45000 + 6000 * math.sin(math.radians(27)),
    )
    assert (x, y) == pytest.approx(expected, abs=300.0)
    groups = {g.key: g for g in b3d.build_groups(floors, placements)}
    assert groups["k1-s1"].site_rotation_deg == pytest.approx(27.0, abs=0.3)
    assert groups["k1-s1"].placement == "cores"


def test_building_whose_cores_do_not_match_stays_aside_with_reason() -> None:
    from tests.test_cad_site_cores import CORE, parking

    under = with_cores(
        built(corps=None, section=None, elevation=BASE - 5000),
        parking(),
        bbox=[0.0, 0.0, 220000.0, 180000.0],
    )
    small = [[(x * 0.72, y * 0.72) for x, y in ring] for ring in CORE]
    tower = with_cores(built(corps="1", section="1", order=1), small)
    placements, _ = placed([under, tower])
    root = placements["k1-s1"]
    assert root.placement == "none"
    assert root.message is not None and "по ядрам" in root.message


SITE_OUTLINE = [[0.0, 0.0], [220000.0, 0.0], [220000.0, 180000.0], [0.0, 180000.0]]


def second_core() -> list[list[tuple[float, float]]]:
    """Второе ядро плана, не похожее на первое: вдвоём они встают на подземку однозначно."""
    from tests.test_cad_site_cores import wall

    return [
        wall(45000, 12000, 5200, 400),
        wall(45000, 12400, 7400, 400, 90),
        wall(48300, 13500, 2600, 300),
        wall(50200, 10000, 6400, 400, 90),
        wall(41000, 15000, 2800, 400),
        wall(53000, 18000, 1800, 1800),
        wall(43000, 6000, 5200, 400),
        wall(55000, 7000, 3600, 400, 90),
        wall(46500, 21500, 3000, 600),
    ]


def site_parking(*, outline: bool = True) -> b3d.BuiltFloor:
    """Подземка 220 x 180 м с двумя ядрами плана секций, повёрнутыми на 27°, и чужими стенами.

    `outline=False` - контур плиты подземки не по размеру листа (план ложится вне контура).
    """
    from tests.test_cad_site_cores import CORE, moved, wall

    rings = moved([*CORE, *second_core()], 27.0, 120000.0, 45000.0)
    rings += [wall(20000 + 9000 * i, 15000 + 4000 * (i % 3), 6000, 300) for i in range(6)]
    rings += [wall(60000, 70000 + 5000 * i, 300, 3000, 90) for i in range(4)]
    under = with_cores(
        built(corps=None, section=None, elevation=BASE - 5000),
        rings,
        bbox=[0.0, 0.0, 220000.0, 180000.0],
    )
    if not outline:
        return under
    floor = under.floor.model_copy(update={"outline": SITE_OUTLINE})
    return b3d.BuiltFloor(floor, under.order, under.axes, under.cores)


def partial_cores() -> list[list[tuple[float, float]]]:
    """Монолит плана: сквозь подземку проходят только два ядра, шесть пилонов 3 x 3 м - свои."""
    from tests.test_cad_site_cores import CORE, wall

    own = [wall(-8000 + 12000 * i, 26000 + 1500 * (i % 2), 3000, 3000) for i in range(6)]
    return [*CORE, *second_core(), *own]


def test_plan_with_partial_core_match_is_placed_by_the_reserve_inside_the_base() -> None:
    """Доля ядер меньше обычной, но второго варианта нет, контур в пределах подземки - резерв."""
    plan = with_cores(built(corps=None, section="1-6", order=1), partial_cores())
    placements, _ = placed([site_parking(), plan])
    root = placements["s1_6"]
    assert (root.placement, root.anchor_key, root.message) == ("cores", "none", None)
    assert root.share is not None
    assert cad_site_cores.RESERVE_SHARE <= root.share < cad_site_cores.MIN_SHARE
    assert root.rotation_deg == pytest.approx(27.0, abs=0.5)
    assert root.offset_mm == pytest.approx((120000.0, 45000.0), abs=500.0)


def test_reserve_is_not_taken_outside_the_base_outline() -> None:
    plan = with_cores(built(corps=None, section="1-6", order=1), partial_cores())
    placements, _ = placed([site_parking(outline=False), plan])
    assert placements["s1_6"].placement == "none"


def test_reserve_is_not_taken_over_a_placed_building_on_the_same_level() -> None:
    from tests.test_cad_site_cores import CORE

    tower = with_cores(
        built(corps="1", section="1", order=1),
        [*CORE, *second_core()],
        bbox=[-8000.0, -5000.0, 58000.0, 30000.0],
    )
    plan = with_cores(built(corps=None, section="1-6", order=2), partial_cores())
    placements, _ = placed([site_parking(), tower, plan])
    assert placements["k1-s1"].placement == "cores"
    lost = placements["s1_6"]
    assert lost.placement == "none"
    assert lost.message is not None and "ложится на «Корп. 1 · сек. 1»" in lost.message


def whole_core() -> list[list[tuple[float, float]]]:
    from tests.test_cad_site_cores import CORE

    return [*CORE, *second_core()]


def site_parking_with(
    copies: list[tuple[list[list[tuple[float, float]]], tuple[float, float]]],
) -> b3d.BuiltFloor:
    """Подземка `site_parking`, где ядро здания стоит ещё в других местах (части ядра) - второй
    вариант посадки с долей 0,56: доля первого 1,0, отрыв 1,8 - ни обычный порог, ни резервный."""
    from tests.test_cad_site_cores import moved

    under = site_parking()
    rings = list(under.cores)
    for part, (x, y) in copies:
        rings += [
            tuple((round(px), round(py)) for px, py in ring) for ring in moved(part, 27.0, x, y)
        ]
    return b3d.BuiltFloor(under.floor, under.order, under.axes, tuple(rings))


def core_part() -> list[list[tuple[float, float]]]:
    whole = whole_core()
    return [*whole[:7], *whole[12:16]]


def core_extra() -> list[list[tuple[float, float]]]:
    """Стены, которых нет в ядре здания: вместе с частью ядра дают своё место другого здания."""
    from tests.test_cad_site_cores import wall

    return [
        wall(-5000, -3000, 15000, 3000),
        wall(-5000, 0, 3000, 12000, 90),
        wall(9000, 6000, 8000, 3000),
        wall(-9000, 14000, 14000, 2500),
    ]


def tower_floors(
    count: int, cores: list[list[tuple[float, float]]] | None = None
) -> list[b3d.BuiltFloor]:
    return [
        with_cores(
            built(corps="1", section="1", order=1 + i, elevation=BASE + 3000 * i),
            cores or whole_core(),
        )
        for i in range(count)
    ]


@pytest.mark.parametrize("floors", [2, 3])
def test_floors_agreeing_on_one_place_are_placed_for_review_below_the_ratio_threshold(
    floors: int,
) -> None:
    parking = site_parking_with([(core_part(), (30000.0, 110000.0))])
    placements, _ = placed([parking, *tower_floors(floors)])
    root = placements["k1-s1"]
    assert root.placement == "cores"
    assert root.rotation_deg == pytest.approx(27.0, abs=0.5)
    assert root.offset_mm == pytest.approx((120000.0, 45000.0), abs=500.0)
    assert root.share is not None and root.share >= 0.9
    assert root.message is not None
    assert root.message.startswith("на проверку: посадка по согласию этажей")
    assert f"{floors} из {floors} этажей" in root.message


def test_one_floor_with_a_close_second_place_stays_aside() -> None:
    parking = site_parking_with([(core_part(), (30000.0, 110000.0))])
    placements, _ = placed([parking, *tower_floors(1)])
    root = placements["k1-s1"]
    assert root.placement == "none"
    assert root.message is not None and "по ядрам не совмещено" in root.message


def test_competitor_on_a_taken_place_is_removed_and_the_building_is_placed_for_review() -> None:
    """Второе место совпадает с уже поставленным зданием на той же отметке: отсеивается."""
    near = [*core_part(), *core_extra()]
    parking = site_parking_with([(near, (30000.0, 110000.0))])
    neighbour = with_cores(
        built(corps="2", section="2", order=5), near, bbox=[0.0, 0.0, 60000.0, 40000.0]
    )
    placements, _ = placed([parking, neighbour, *tower_floors(1)])
    assert placements["k2-s2"].placement == "cores" and placements["k2-s2"].message is None
    root = placements["k1-s1"]
    assert root.placement == "cores"
    assert root.offset_mm == pytest.approx((120000.0, 45000.0), abs=500.0)
    assert root.message is not None
    assert root.message.startswith("на проверку: посадка после отсева конкурентов")
    assert "до отсева 56%" in root.message


def test_competitor_outside_the_base_outline_is_removed() -> None:
    parking = site_parking_with([(core_part(), (219000.0, 176000.0))])
    placements, _ = placed([parking, *tower_floors(1)])
    root = placements["k1-s1"]
    assert root.placement == "cores"
    assert root.message is not None and "вне плиты подземки" in root.message


def test_competitor_on_another_level_is_not_taken_by_the_building_on_it() -> None:
    """Башня на стилобате: контуры накладываются, но этажи на разных отметках - место свободно."""
    outline = [[0.0, 0.0], [6000.0, 0.0], [6000.0, 4000.0], [0.0, 4000.0]]
    sample = tuple(cad_site_cores.area_samples(outline))
    footprint = b3d._Footprint(sample, (3000.0, 2000.0), ((BASE, sample),))
    variant = cad_site_cores.CoreVariant(0.0, 1000.0, 1000.0, 0.5)
    base = [[0.0, 0.0], [20000.0, 0.0], [20000.0, 20000.0], [0.0, 20000.0]]
    podium = [(float(x) + 1000.0, float(y) + 1000.0) for x, y in outline]
    assert b3d._variant_verdict(variant, footprint, [(BASE, podium)], base) == "taken"
    assert b3d._variant_verdict(variant, footprint, [(BASE + 3000, podium)], base) is None
    far = cad_site_cores.CoreVariant(0.0, 30000.0, 1000.0, 0.5)
    assert b3d._variant_verdict(far, footprint, [], base) == "outside"


def test_without_core_match_the_larger_axes_cluster_stays_the_reference() -> None:
    """Паркинг ни с чем не совпал по ядрам - секции, связанные осями, остаются вместе."""
    from tests.test_cad_site_cores import parking

    under = with_cores(
        built(
            corps=None,
            section=None,
            elevation=BASE - 4000,
            axes=axes_block({"01": 1000.0, "02": 9000.0}, {"0А": 1000.0, "0Б": 9000.0}),
        ),
        parking(),
        bbox=[0.0, 0.0, 220000.0, 180000.0],
    )
    v1, h1 = section_axes("1", 20000.0, 10000.0)
    v2, h2 = section_axes("2", 50000.0, 10000.0)
    summary = built(
        corps=None, section=None, elevation=None, order=1, axes=axes_block(v1 | v2, h1 | h2)
    )
    first = built(corps="1", section=None, order=2, axes=axes_block(*section_axes("1")))
    second = built(corps="2", section=None, order=3, axes=axes_block(*section_axes("2")))
    placements, _ = placed([under, summary, first, second])
    assert placements["k1"].placement == "axes"
    assert placements["k1"].offset_mm == pytest.approx((20000.0, 10000.0))
    parking_key = next(k for k, p in placements.items() if p.placement == "none")
    message = placements[parking_key].message
    assert message is not None and "опора объекта" in message


def test_typical_floor_keeps_one_slab_despite_marks() -> None:
    """Типовой этаж: знаки площадок лестниц не разбивают плиту на ступени."""
    title = {"corps": "9", "section": "3", "floors": [14], "text": "План 14 этажа", "kind": "floor"}
    floor = floor_of(raw_document(title={**title, "marks_mm": [47600]}), level_extras())
    assert floor.levels == []


def test_small_level_zone_takes_the_floor_level() -> None:
    """Площадка лестницы (меньше 25 м²) на кровле - на основном уровне, а не дырой и не ступенью."""
    extras = level_extras()
    extras["levels"]["zones"][1]["shell"] = [
        [10000, 10000],
        [14000, 10000],
        [14000, 14000],
        [10000, 14000],
    ]
    floor = floor_of(roof_document(), extras)
    assert [(z.top_mm, z.source) for z in floor.levels] == [(99050, "marks"), (99300, "base")]


def test_tower_follows_its_core_anchor_with_rotation() -> None:
    """Сводный первый этаж крыла встал по ядрам с поворотом; башня с общими осями - за ним."""
    from tests.test_cad_site_cores import CORE, parking

    under = with_cores(
        built(corps=None, section=None, elevation=BASE - 5000),
        parking(),
        bbox=[0.0, 0.0, 220000.0, 180000.0],
    )
    wing = with_cores(
        built(
            corps=None, section="1-2", order=1, axes=axes_block(*section_axes("1", 3000.0, 2000.0))
        ),
        CORE,
        bbox=[0.0, 0.0, 60000.0, 40000.0],
    )
    tower = built(corps="1", section="1", order=2, axes=axes_block(*section_axes("1")))
    placements, _ = placed([under, wing, tower])
    anchor = placements["s1_2"]
    assert anchor.placement == "cores" and anchor.rotation_deg == pytest.approx(27.0, abs=0.3)
    follower = placements["k1-s1"]
    assert (follower.placement, follower.anchor_key) == ("axes", "s1_2")
    assert follower.rotation_deg == pytest.approx(anchor.rotation_deg)
    # Сдвиг башни в системе крыла (3000, 2000) поворачивается вместе с крылом.
    sx, sy = (
        3000 * math.cos(math.radians(27)) - 2000 * math.sin(math.radians(27)),
        (3000 * math.sin(math.radians(27)) + 2000 * math.cos(math.radians(27))),
    )
    assert follower.offset_mm == pytest.approx(
        (anchor.offset_mm[0] + sx, anchor.offset_mm[1] + sy), abs=100.0
    )


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("Секции 8, 9, 10, 15-16, 17, 18, 19, 20. План тех. пространств и тех. этажа", True),
        ("Секции 1, 2, 3. План кровли", True),
        ("Секции 7-14. План 1 этажа на отм. +0.500 - +1,050.", False),
        ("Секции 19-20. План 1 этажа", False),
        ("Корпус 12. Секции 8-10. План кровли на отм. +30,450", False),
        ("Секция 17. План 10 этажа", False),
        (None, False),
    ],
)
def test_summary_sheet_is_recognised_by_stamp_title(title: str | None, expected: bool) -> None:
    assert b3d.is_summary_sheet(title) is expected


@pytest.mark.parametrize(
    ("section", "expected"),
    [("8, 9, 10, 15-16", True), ("7-14", False), ("4,5", False), ("1,,", False), (None, False)],
)
def test_summary_sheet_is_recognised_by_passport_section(
    section: str | None, expected: bool
) -> None:
    assert b3d.is_summary_section(section) is expected


@pytest.mark.parametrize(
    ("stamp", "section"),
    [
        ("Секции 8, 9, 10, 15-16, 17, 18, 19, 20. План тех. пространств", None),
        # Перечня в штампе нет, он в паспорте листа.
        ("План тех. пространств и тех. этажа в объеме автостоянки", "8,9,10,15-16,17"),
    ],
)
def test_summary_sheet_gets_own_group_and_no_axes(stamp: str, section: str | None) -> None:
    """Сводный лист техпространств секций: своя группа, оси в связях не участвуют."""
    title = {"corps": None, "section": "17", "floors": [], "text": "секции 17", "kind": "technical"}
    raw = raw_document(title=title)
    raw["axes"] = axes_block(*section_axes("17"))
    ref = b3d.SheetRef(
        job_id=uuid.uuid4(),
        revision_id=uuid.uuid4(),
        document_id=uuid.uuid4(),
        page_index=7,
        view=1,
        label="АР1.2 · лист 8",
        order=(0.0, 0.0, 7, 1),
        overrides=NO_LEVELS,
        walls_key="k",
        stamp_title=stamp,
        passport_section=section,
    )
    item = b3d._sheet_floor(ref, raw, FRAME, None, False)
    assert item.floor is not None
    assert item.floor.group_key.startswith("summary-")
    assert item.floor.group_label == "Сводный лист · АР1.2 · лист 8"
    assert not item.axes.usable


def test_project_without_floors_has_no_placements() -> None:
    """Проект без готовых этажей: пусто, а не ошибка (раньше `max()` от пустого - 500)."""
    assert b3d.place_site([], []) == {}
    assert b3d.place_by_cores([], [], {}) == {}


def test_oblique_axes_go_to_mm_but_not_into_alignment() -> None:
    # cad_walls v1.19: ось под углом к листу - точка и угол на странице; в мм DXF y вверх.
    block = axes_block(REF_X, REF_Y)
    block["items"].append(
        {"label": "7/1", "orient": "oblique", "angle_deg": 64.0, "point_pt": [600.0, 300.0]}
    )
    block["items"].append({"label": "bad", "orient": "oblique", "angle_deg": "x"})
    axes = b3d.axes_in_mm({"axes": block}, FRAME)
    assert axes.usable and set(axes.vertical) == set(REF_X)
    (oblique,) = axes.oblique
    assert oblique.label == "7/1"
    assert oblique.point_mm == pytest.approx((1000.0, 400.0))
    assert oblique.direction == pytest.approx(
        (math.cos(math.radians(64.0)), -math.sin(math.radians(64.0)))
    )


def test_only_oblique_axes_are_kept_with_alignment_message() -> None:
    block = {
        "status": "found",
        "items": [
            {"label": "1", "orient": "oblique", "angle_deg": 31.0, "point_pt": [200.0, 200.0]},
            {"label": "А", "orient": "oblique", "angle_deg": 121.0, "point_pt": [250.0, 260.0]},
        ],
    }
    axes = b3d.axes_in_mm({"axes": block}, FRAME)
    assert not axes.usable and len(axes.oblique) == 2
    assert axes.message == b3d.MESSAGE_AXES_OBLIQUE_ONLY


# ------------------------------------------------------------------ многочастная плита

SECOND_PART = [[8000.0, 0.0], [10000.0, 0.0], [10000.0, 3000.0], [8000.0, 3000.0]]


def two_part_extras() -> dict[str, Any]:
    extras = raw_extras()
    extras["slab"]["parts"] = [
        {"shell": extras["slab"]["shell"], "area_mm2": 24_000_000.0},
        {"shell": SECOND_PART, "area_mm2": 6_000_000.0},
    ]
    extras["slab"]["area_mm2"] = 30_000_000.0
    return extras


def test_two_part_slab_gives_main_outline_and_extra_part_with_total_bbox() -> None:
    floor = floor_of(raw_document(), two_part_extras())
    assert floor.outline == [[0.0, 0.0], [6000.0, 0.0], [6000.0, 4000.0], [0.0, 4000.0]]
    assert floor.outline_parts == [SECOND_PART]
    assert floor.bbox == [0.0, 0.0, 10000.0, 4000.0]


def test_slab_without_parts_has_no_extra_outline_parts() -> None:
    floor = floor_of(raw_document(), raw_extras())
    assert floor.outline_parts == []
    assert floor.bbox == [0.0, 0.0, 6000.0, 4000.0]


def test_shift_and_turn_move_extra_outline_parts_with_the_floor() -> None:
    floor = floor_of(raw_document(), two_part_extras())
    moved = b3d._shifted(floor, 1000.0, -500.0)
    assert moved.outline_parts == [[[x + 1000.0, y - 500.0] for x, y in SECOND_PART]]
    turned = b3d._rotated(floor, 90.0, 10.0, 20.0)
    # R(90): (x, y) -> (-y, x), затем сдвиг (10, 20).
    assert turned.outline_parts == [
        [[10.0, 8020.0], [10.0, 10020.0], [-2990.0, 10020.0], [-2990.0, 8020.0]]
    ]


def test_finish_without_own_elevation_still_raises_the_clean_floor() -> None:
    floor = floor_of(raw_document(floor_elevation_mm=None, floor_finish_mm=100), raw_extras())
    assert (floor.elevation_known, floor.base_z_mm, floor.floor_z_mm) == (False, 0, 100)
