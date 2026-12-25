"""Юнит- и интеграционные тесты чтения `Region` и ROI-фильтрации монолита КР (ADR-0008)."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.cad_worker import monolith_ai_review
from app.contracts.cad_monolith import (
    MonolithDiagnosticsFile,
    MonolithElementFile,
    MonolithPageFile,
    MonolithSheetMeta,
    MonolithSlabFrames,
    MonolithTotalFile,
)
from app.core.workspace import DEV_WORKSPACE_ID
from app.domain import DocumentKind, RegionShape
from app.models import Document, DocumentRevision, Project, Region, Sheet
from app.services.cad_monolith_regions import (
    _VIEW_REASONS,
    VIEW_AXES_NOTE,
    SheetRegionContext,
    check_plan_masks,
    classify_sheet_regions,
    filter_page_elements_by_regions,
    is_recomputed_note,
    load_revision_region_contexts,
    normalize_point_from_mediabox,
    select_monolith_plan_pages,
)


def _rect_poly(x0: float, y0: float, x1: float, y1: float) -> list[list[list[list[float]]]]:
    return [[[[x0, y0], [x1, y0], [x1, y1], [x0, y1]]]]


def _make_page(
    *,
    elements: list[MonolithElementFile],
    page_size_pt: list[float] | None = None,
    rotation: int = 0,
) -> MonolithPageFile:
    totals: dict[str, MonolithTotalFile] = {}
    for el in elements:
        prev = totals.get(el.element_class)
        n = (prev.n if prev else 0) + 1
        area: float | None
        if el.area_m2 is not None:
            area = (prev.area_m2 if prev and prev.area_m2 is not None else 0.0) + el.area_m2
        else:
            area = prev.area_m2 if prev else None
        totals[el.element_class] = MonolithTotalFile(n=n, area_m2=area)
    return MonolithPageFile(
        page=1,
        status="ok",
        sheet=MonolithSheetMeta(kind="vertical", mode="vector_hatch", title="План"),
        elements=elements,
        totals=totals,
        diagnostics=MonolithDiagnosticsFile(
            page_size_pt=[1000.0, 500.0] if page_size_pt is None else page_size_pt,
            rotation=rotation,
        ),
    )


def test_slab_frames_report_conflict_and_unmodeled_fill_without_changing_geometry() -> None:
    poly = _rect_poly(20, 20, 300, 240)
    poly[0][0].append([20, 20])
    page = _make_page(
        elements=[
            MonolithElementFile(
                id="adjacent",
                element_class="review",
                polygons_pt=poly,
                details={"roi": 1, "reason": "adjacent_fill"},
            )
        ]
    )
    page.sheet.kind = "horizontal"
    page.diagnostics.directed_roi = 1
    page.diagnostics.slab_frames = MonolithSlabFrames.model_validate(
        {
            "title_levels_mm": [4200],
            "frames": [
                {
                    "element_id": name,
                    "bounds_pt": [40, 40, 60, 60],
                    "top_mm": top,
                    "thickness_mm": 250,
                }
                for name, top in [("adjacent", 4100), ("filtered", 3000)]
            ],
            "unmatched": 1,
        }
    )
    model, notes = check_plan_masks(page, None)
    assert not model and page.elements[0].polygons_pt == poly
    assert any("+4,200 м, в марках +4,100 м" in note for note in notes)
    assert any("спорной заливке" in note for note in notes)
    assert any("привязать марок толщины: 2" in note for note in notes)
    assert not any("+3,000" in note for note in notes)


def test_rejected_scale_does_not_claim_successful_fallback() -> None:
    page = _make_page(elements=[])
    page.status = "scale_unconfirmed"
    page.diagnostics.view_fallback = "direction_mismatch"
    model, notes = check_plan_masks(page, None)
    assert not model and "Вид не построен: масштабы по X и Y не совпадают" in notes


@pytest.mark.parametrize("has_masks", [True, False])
def test_raster_limit_locates_failed_view_and_distinguishes_sheet_masks(has_masks: bool) -> None:
    page = _make_page(
        elements=[
            MonolithElementFile(
                id="wall", element_class="wall", polygons_pt=_rect_poly(10, 10, 60, 30)
            )
        ]
        if has_masks
        else []
    )
    page.diagnostics.view_fallback = "raster_component_budget"
    assert "raster_limit_roi" not in page.diagnostics.model_dump()
    _, legacy = check_plan_masks(page, None)
    assert any("отдельных фрагментов" in n and "Вид 1." not in n for n in legacy)
    page.diagnostics.raster_limit_roi = 2
    _, notes = check_plan_masks(page, None)
    (message,) = [n for n in notes if "Вид 1.2:" in n]
    assert "узкие вырезы" in message
    assert ("разбор целого листа" in message) == has_masks
    assert ("обводка не построена" in message) != has_masks


def test_auto_views_exclude_ambiguous_and_open_masks_after_rotation() -> None:
    def wall(name: str, y: float) -> MonolithElementFile:
        shape = _rect_poly(50, y, 100, y + 20)
        if name != "open":
            shape[0][0].append([50, y])
        return MonolithElementFile(
            id=name, element_class="wall", polygons_pt=shape, details={"view": "old"}
        )

    page = _make_page(
        elements=[wall("right", 80), wall("both", 480), wall("open", 700)], rotation=90
    )
    ctx = SheetRegionContext(1, [[0.0, 0.0, 0.6, 1.0], [0.4, 0.0, 1.0, 1.0]], [], [])
    model, notes = check_plan_masks(page, ctx)
    assert model and [e.details.get("view") for e in page.elements] == ["1.2", None, None]
    assert any("1.1: нет конструкций" in n for n in notes)
    assert any("контуров: 2" in n for n in notes)


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_normalize_point_matches_inverse_of_denormalize(rotation: int) -> None:
    size = [1000.0, 500.0]
    x0, y0, x1, y1 = 120.0, 80.0, 420.0, 260.0
    ua, va = normalize_point_from_mediabox(x0, y0, size, rotation)
    ub, vb = normalize_point_from_mediabox(x1, y1, size, rotation)
    bbox_norm = [min(ua, ub), min(va, vb), max(ua, ub), max(va, vb)]
    restored = monolith_ai_review.denormalize_bbox_to_mediabox(bbox_norm, size, rotation)
    assert restored == pytest.approx([x0, y0, x1, y1])


def test_normalize_point_rejects_invalid_inputs() -> None:
    with pytest.raises(ValueError):
        normalize_point_from_mediabox(10.0, 10.0, [1000.0], 0)
    with pytest.raises(ValueError):
        normalize_point_from_mediabox(10.0, 10.0, [0.0, 500.0], 0)
    with pytest.raises(ValueError):
        normalize_point_from_mediabox(float("nan"), 10.0, [1000.0, 500.0], 0)
    with pytest.raises(ValueError):
        normalize_point_from_mediabox(10.0, 10.0, [1000.0, 500.0], 45)


def test_filter_elements_fallbacks_when_context_or_geometry_missing() -> None:
    el = MonolithElementFile(
        id="w1",
        **{"class": "wall"},
        area_m2=5.0,
        polygons_pt=_rect_poly(100, 100, 200, 150),
    )
    page = _make_page(elements=[el])
    same, removed = filter_page_elements_by_regions(page, None)
    assert same is page and removed == 0

    empty_ctx = SheetRegionContext(1, [], [], [])
    same2, removed2 = filter_page_elements_by_regions(page, empty_ctx)
    assert same2 is page and removed2 == 0

    bad_size_page = _make_page(elements=[el], page_size_pt=[0.0, 500.0])
    ctx = SheetRegionContext(1, [[0.1, 0.1, 0.8, 0.8]], [[0.8, 0.8, 1.0, 1.0]], [])
    same3, removed3 = filter_page_elements_by_regions(bad_size_page, ctx)
    assert same3 is bad_size_page and removed3 == 0


def test_filter_elements_drops_stamp_and_outside_plan_and_recomputes_totals() -> None:
    # Page size 1000 x 500, rotation=0 -> u = x/1000, v = y/500.
    wall_in_plan = MonolithElementFile(
        id="w_in",
        **{"class": "wall"},
        area_m2=10.5,
        polygons_pt=_rect_poly(200, 100, 400, 200),  # [0.2, 0.2, 0.4, 0.4]
    )
    wall_in_pad = MonolithElementFile(
        id="w_pad",
        **{"class": "wall"},
        area_m2=2.25,
        polygons_pt=_rect_poly(80, 100, 95, 150),  # u in [0.08, 0.095], plan starts at 0.10
    )
    col_in_stamp = MonolithElementFile(
        id="c_stamp",
        **{"class": "column"},
        area_m2=0.5,
        polygons_pt=_rect_poly(850, 420, 950, 480),  # [0.85, 0.84, 0.95, 0.96] -> stamp
    )
    col_outside = MonolithElementFile(
        id="c_out",
        **{"class": "column"},
        area_m2=0.4,
        polygons_pt=_rect_poly(10, 10, 30, 30),  # [0.01, 0.02, 0.03, 0.06] -> outside plan+pad
    )
    # Элемент на границе плана и таблицы, >50% внутри плана -> защищён от исключения.
    protected_wall = MonolithElementFile(
        id="w_prot",
        **{"class": "wall"},
        area_m2=4.0,
        polygons_pt=_rect_poly(600, 100, 750, 200),  # [0.60, 0.20, 0.75, 0.40]
    )

    ctx = SheetRegionContext(
        page_number=1,
        plan_regions_norm=[[0.10, 0.10, 0.70, 0.80]],
        exclude_regions_norm=[
            [0.80, 0.80, 1.00, 1.00],  # stamp
            # таблица пересекает край protected_wall (перекрытие с планом 0.67 >= 0.3)
            [0.67, 0.15, 0.80, 0.45],
        ],
        legend_notes=[],
    )
    page = _make_page(
        elements=[wall_in_plan, wall_in_pad, col_in_stamp, col_outside, protected_wall]
    )

    filtered, removed = filter_page_elements_by_regions(page, ctx, plan_pad=0.02)
    assert removed == 2
    assert [el.id for el in filtered.elements] == ["w_in", "w_pad", "w_prot"]
    assert set(filtered.totals) == {"wall"}
    assert filtered.totals["wall"].n == 3
    assert filtered.totals["wall"].area_m2 == pytest.approx(16.75)


def test_filter_elements_respects_page_rotation() -> None:
    # Page size [1000, 500], rotation=90: u = (1000 - y)/1000, v = x/500.
    # Point (100..200, 600..700) -> u in [0.3, 0.4], v in [0.2, 0.4] (inside plan).
    # Point (400..450, 50..150) -> u in [0.85, 0.95], v in [0.8, 0.9] (inside stamp).
    in_plan = MonolithElementFile(
        id="el_ok",
        **{"class": "wall"},
        area_m2=8.0,
        polygons_pt=_rect_poly(100, 600, 200, 700),
    )
    in_stamp = MonolithElementFile(
        id="el_stamp",
        **{"class": "wall"},
        area_m2=1.0,
        polygons_pt=_rect_poly(400, 50, 450, 150),
    )
    page = _make_page(elements=[in_plan, in_stamp], page_size_pt=[1000.0, 500.0], rotation=90)
    ctx = SheetRegionContext(
        page_number=1,
        plan_regions_norm=[[0.1, 0.1, 0.7, 0.7]],
        exclude_regions_norm=[[0.8, 0.75, 1.0, 1.0]],
        legend_notes=[],
    )
    filtered, removed = filter_page_elements_by_regions(page, ctx)
    assert removed == 1
    assert [el.id for el in filtered.elements] == ["el_ok"]
    assert filtered.totals["wall"].n == 1
    assert filtered.totals["wall"].area_m2 == pytest.approx(8.0)


def test_classify_sheet_regions_unit_without_db() -> None:
    regions = [
        Region(
            sheet_id=uuid.uuid4(),
            external_block_id="img_plan",
            block_type="image",
            shape_type=RegionShape.RECTANGLE,
            coords_norm=[0.05, 0.05, 0.70, 0.80],
            raw_content_md="Схема расположения плит перекрытия",
            legacy_metadata={"type": "план"},
        ),
        Region(
            sheet_id=uuid.uuid4(),
            external_block_id="img_sec",
            block_type="image",
            shape_type=RegionShape.RECTANGLE,
            coords_norm=[0.72, 0.05, 0.95, 0.35],
            raw_content_md="Узел А (деталь)",
            legacy_metadata={},
        ),
        Region(
            sheet_id=uuid.uuid4(),
            external_block_id="stamp",
            block_type="stamp",
            shape_type=RegionShape.RECTANGLE,
            coords_norm=[0.75, 0.82, 0.99, 0.99],
            raw_content_md="Бетон В25",
            legacy_metadata={},
        ),
        Region(
            sheet_id=uuid.uuid4(),
            external_block_id="tbl_leg",
            block_type="table",
            shape_type=RegionShape.RECTANGLE,
            coords_norm=[0.72, 0.40, 0.98, 0.78],
            raw_content_md="Условные обозначения: стены монолитные t=200\x00",
            legacy_metadata={},
        ),
        Region(
            sheet_id=uuid.uuid4(),
            external_block_id="bad_coords",
            block_type="image",
            shape_type=RegionShape.RECTANGLE,
            coords_norm=[0.9, 0.1, 0.2, 0.5],
            raw_content_md="План",
            legacy_metadata={},
        ),
    ]
    ctx = classify_sheet_regions(1, regions)
    assert ctx.plan_regions_norm == [[0.05, 0.05, 0.70, 0.80]]
    assert len(ctx.exclude_regions_norm) == 3
    assert len(ctx.legend_notes) == 1
    assert "\x00" not in ctx.legend_notes[0]

    # Fallback на крупнейший image >= 0.15 при отсутствии явных ключевых слов плана.
    fallback_ctx = classify_sheet_regions(
        2,
        [
            Region(
                sheet_id=uuid.uuid4(),
                external_block_id="small",
                block_type="image",
                shape_type=RegionShape.RECTANGLE,
                coords_norm=[0.0, 0.0, 0.2, 0.2],
                raw_content_md="",
                legacy_metadata={},
            ),
            Region(
                sheet_id=uuid.uuid4(),
                external_block_id="big",
                block_type="image",
                shape_type=RegionShape.RECTANGLE,
                coords_norm=[0.1, 0.1, 0.8, 0.8],
                raw_content_md="",
                legacy_metadata={},
            ),
        ],
    )
    assert fallback_ctx.plan_regions_norm == [[0.1, 0.1, 0.8, 0.8]]
    assert fallback_ctx.auto_plan is False


def _recognized_image(summary: str, *, sheet_title: str = "План стен") -> Region:
    return Region(
        sheet_id=uuid.uuid4(),
        external_block_id="synthetic-image",
        block_type="image",
        shape_type=RegionShape.RECTANGLE,
        coords_norm=[0.13, 0.21, 0.67, 0.81],
        raw_content_md=(
            f"> **Stamp:** Наименование листа: {sheet_title} | Stage: Р\n\n"
            f"**[IMAGE]** | Type: План\n\n**Summary:** {summary}\n\n"
            "**Verification:** Сопоставить со схемой расположения колонн."
        ),
        legacy_metadata={"type": "план"},
    )


@pytest.mark.parametrize(
    ("summary", "title"),
    [
        ("Два сечения фундамента с выноской на план.", "План фундамента"),
        ("Конструктивные узлы по плану перекрытия.", "План перекрытия"),
        ("Таблица марок стен.", "План стен"),
        ("Схема расположения стальных балок.", "Конструкции"),
        ("План перекрытия в осях.", "Металлические конструкции"),
        ("План раскладки мембран.", "Схема гидроизоляции"),
        ("Схема гидроизоляции подземной стены.", "Конструкции"),
        ("Схема нагрузок на покрытие в виде плана с разбивкой зон.", "Нагрузки"),
        ("Схема расположения малых архитектурных форм.", "План"),
        ("План этажа со схемой пожарных отсеков.", "План"),
    ],
)
def test_non_plan_subject_overrides_plan_label(summary: str, title: str) -> None:
    image = _recognized_image(summary, sheet_title=title)
    ctx = classify_sheet_regions(1, [image])
    assert ctx.auto_plan is False
    assert ctx.plan_regions_norm == []
    assert ctx.exclude_regions_norm == [image.coords_norm]


def test_fragment_with_section_references_takes_priority_over_hatched_key_plan() -> None:
    plan = _recognized_image("Плановый фрагмент фундаментной плиты, отметки и разрезы 1-1, 2-2.")
    key = _recognized_image("План здания с нумерацией зон 1–5. Зона 2 выделена штриховкой.")
    key.coords_norm = [0.74, 0.1, 0.96, 0.25]
    ctx = classify_sheet_regions(1, [key, plan])
    assert ctx.plan_regions_norm == [plan.coords_norm]
    assert ctx.exclude_regions_norm == [key.coords_norm]
    assert classify_sheet_regions(1, [key]).plan_regions_norm == [key.coords_norm]
    slab = _recognized_image("План плиты с нумерацией зон 1–5. Штриховка утолщений.")
    slab.coords_norm = key.coords_norm
    assert classify_sheet_regions(1, [plan, slab]).plan_regions_norm == [
        plan.coords_norm,
        slab.coords_norm,
    ]
    axes = _recognized_image("План с выделенной зоной в осях 1–5 и Б–Г.")
    axes.coords_norm = key.coords_norm
    assert classify_sheet_regions(1, [plan, axes]).plan_regions_norm == [
        plan.coords_norm,
        axes.coords_norm,
    ]


def test_select_plan_rois_on_mixed_sheet_and_preserve_manual_selection() -> None:
    plan = _recognized_image("План плиты с указателями сечений.")
    section = _recognized_image("Поперечный разрез по стене.")
    section.coords_norm = [0.71, 0.15, 0.98, 0.42]
    mixed = classify_sheet_regions(7, [section, plan])
    assert mixed.plan_regions_norm == [plan.coords_norm]
    assert mixed.exclude_regions_norm == [section.coords_norm]
    assert mixed.auto_plan is True

    missing = classify_sheet_regions(3, [])
    rejected = classify_sheet_regions(1, [section])
    contexts = {7: mixed, 1: rejected, 3: missing}
    assert missing.plan_regions_norm == missing.exclude_regions_norm == []
    assert select_monolith_plan_pages(contexts, None) == [3, 7]
    assert select_monolith_plan_pages(contexts, [7, 1]) == [7, 1]
    assert select_monolith_plan_pages(contexts, []) == []
    assert select_monolith_plan_pages({1: rejected}, None) == []
    assert select_monolith_plan_pages({3: missing}, None) is None
    assert select_monolith_plan_pages({}, None) is None


@pytest.mark.parametrize("subject", ["Геологический разрез грунта", "Узел гидроизоляции стены"])
def test_legend_key_plan_is_not_a_structural_plan(subject: str) -> None:
    main = _recognized_image(subject)
    key = _recognized_image("Условные обозначения. Ниже дан план с линией разреза.")
    key.coords_norm = [0.71, 0.19, 0.93, 0.42]
    ctx = classify_sheet_regions(1, [key, main])
    assert ctx.auto_plan is False
    assert ctx.plan_regions_norm == []
    assert key.coords_norm in ctx.exclude_regions_norm

    # Даже меньший по площади самостоятельный план со своей легендой сохраняется.
    plan = _recognized_image("План стен с условными обозначениями.")
    plan.coords_norm = key.coords_norm
    mixed = classify_sheet_regions(1, [main, plan])
    assert mixed.plan_regions_norm == [plan.coords_norm]
    assert mixed.auto_plan is True


@pytest.mark.parametrize(
    ("meta", "selected"),
    [
        ({"recognition": [{"view": {"type": "План"}}]}, True),
        ({"recognition": {"title": "Схема расположения стен"}}, True),
        ({"recognition": {"title": "Разрез", "type": "План"}}, False),
        ({"crop_url": "https://example.invalid/план", "stamp": {"title": "План"}}, False),
    ],
)
def test_missing_markdown_uses_only_legacy_view_fields(
    meta: dict[str, object], selected: bool
) -> None:
    image = _recognized_image("")
    image.raw_content_md = None
    image.legacy_metadata = meta
    image.coords_norm = [0.1, 0.1, 0.3, 0.4]
    ctx = classify_sheet_regions(1, [image])
    assert ctx.auto_plan is selected
    assert ctx.plan_regions_norm == ([image.coords_norm] if selected else [])


async def test_load_revision_region_contexts_classifies_regions_read_only(
    db_session: AsyncSession,
) -> None:
    project = Project(workspace_id=DEV_WORKSPACE_ID, name="КР Регионы")
    db_session.add(project)
    await db_session.flush()
    doc = Document(
        project_id=project.id,
        display_name="kr.pdf",
        discipline="КР",
        document_kind=DocumentKind.PDF,
    )
    db_session.add(doc)
    await db_session.flush()
    revision = DocumentRevision(
        document_id=doc.id,
        source_filename="kr.pdf",
        source_mime="application/pdf",
        source_size=1024,
        source_sha256="b" * 64,
        storage_key=f"test/{uuid.uuid4()}/kr.pdf",
    )
    db_session.add(revision)
    await db_session.flush()

    # Лист 0 (page=1): явный план, разрез (исключить), штамп, таблица-легенда, невалидный bbox.
    s0 = Sheet(revision_id=revision.id, page_index=0)
    # Лист 1 (page_number=2): без ключевых слов плана -> fallback на самый крупный image >= 0.15.
    s1 = Sheet(revision_id=revision.id, page_index=1)
    db_session.add_all([s0, s1])
    await db_session.flush()

    db_session.add_all(
        [
            Region(
                sheet_id=s0.id,
                external_block_id="b1",
                ordinal=1,
                block_type="image",
                shape_type=RegionShape.RECTANGLE,
                coords_norm=[0.05, 0.05, 0.70, 0.80],
                raw_content_md="Схема расположения вертикальных конструкций",
                legacy_metadata={"type": "план"},
            ),
            Region(
                sheet_id=s0.id,
                external_block_id="b2",
                ordinal=2,
                block_type="image",
                shape_type=RegionShape.RECTANGLE,
                coords_norm=[0.72, 0.05, 0.95, 0.40],
                raw_content_md="Разрез 1-1 по стене",
                legacy_metadata={},
            ),
            Region(
                sheet_id=s0.id,
                external_block_id="b3",
                ordinal=3,
                block_type="stamp",
                shape_type=RegionShape.RECTANGLE,
                coords_norm=[0.75, 0.82, 0.99, 0.99],
                raw_content_md="Примечания: бетон B25",  # stamp не должен попадать в legend_notes
                legacy_metadata={},
            ),
            Region(
                sheet_id=s0.id,
                external_block_id="b4",
                ordinal=4,
                block_type="table",
                shape_type=RegionShape.RECTANGLE,
                coords_norm=[0.72, 0.45, 0.98, 0.78],
                raw_content_md="Условные обозначения: стены монолитные t=200 бетон В25",
                legacy_metadata={},
            ),
            Region(
                sheet_id=s0.id,
                external_block_id="b5",
                ordinal=5,
                block_type="text",
                shape_type=RegionShape.RECTANGLE,
                coords_norm=[0.1, 0.85, 0.6, 0.95],
                raw_content_md="Примечания: плита перекрытия h=220 " + ("X" * 500),
                legacy_metadata={},
            ),
            Region(
                sheet_id=s0.id,
                external_block_id="b_bad",
                ordinal=6,
                block_type="image",
                shape_type=RegionShape.RECTANGLE,
                coords_norm=[0.8, 0.2, 0.1, 0.5],  # невалидный x0 > x1
                raw_content_md="План этажа",
                legacy_metadata={},
            ),
            # Лист 2: маленький и крупный image без явных слов плана.
            Region(
                sheet_id=s1.id,
                external_block_id="s1_small",
                ordinal=1,
                block_type="image",
                shape_type=RegionShape.RECTANGLE,
                coords_norm=[0.0, 0.0, 0.2, 0.2],  # area = 0.04 < 0.15
                raw_content_md="логотип",
                legacy_metadata={},
            ),
            Region(
                sheet_id=s1.id,
                external_block_id="s1_big",
                ordinal=2,
                block_type="image",
                shape_type=RegionShape.RECTANGLE,
                coords_norm=[0.1, 0.1, 0.8, 0.8],  # area = 0.49 >= 0.15
                raw_content_md="",
                legacy_metadata={},
            ),
        ]
    )
    await db_session.commit()

    before_count = await db_session.scalar(select(func.count()).select_from(Region))

    contexts = await load_revision_region_contexts(db_session, revision_id=revision.id)
    assert sorted(contexts) == [1, 2]

    c1 = contexts[1]
    assert c1.page_number == 1
    assert c1.plan_regions_norm == [[0.05, 0.05, 0.70, 0.80]]
    assert len(c1.exclude_regions_norm) == 3  # разрез + stamp + table
    assert [0.72, 0.05, 0.95, 0.40] in c1.exclude_regions_norm
    assert [0.75, 0.82, 0.99, 0.99] in c1.exclude_regions_norm
    assert [0.72, 0.45, 0.98, 0.78] in c1.exclude_regions_norm
    assert len(c1.legend_notes) == 2
    assert all("\x00" not in note for note in c1.legend_notes)
    assert all(len(note) <= 400 for note in c1.legend_notes)
    assert any("Условные обозначения" in note for note in c1.legend_notes)

    c2 = contexts[2]
    assert c2.plan_regions_norm == [[0.1, 0.1, 0.8, 0.8]]
    assert c2.exclude_regions_norm == []

    # Фильтр по 1-based pages.
    only_page2 = await load_revision_region_contexts(db_session, revision_id=revision.id, pages=[2])
    assert list(only_page2) == [2]

    # Таблица regions не изменялась.
    after_count = await db_session.scalar(select(func.count()).select_from(Region))
    assert after_count == before_count


def test_check_plan_masks_reports_off_grid_verticals_and_kept_mask() -> None:
    def column(ident: str, **details: object) -> MonolithElementFile:
        return MonolithElementFile(id=ident, element_class="column", details=dict(details))

    page = MonolithPageFile(
        page=1,
        status="ok",
        sheet=MonolithSheetMeta(kind="vertical"),
        elements=[column("a"), column("b", outside_grid=True), column("c", outside_grid=True)],
    )
    _, notes = check_plan_masks(page, None)
    assert "Вне сетки корпуса: 2, в сборку не включены" in notes
    assert not any("повторной проверке" in note for note in notes)

    page.elements = [column("a")]
    page.diagnostics.protected_scale_rejection = "ambiguous_scale"
    _, notes = check_plan_masks(page, None)
    assert not any("Вне сетки" in note for note in notes)
    assert (
        "Масштаб не подтверждён при повторной проверке: "
        "есть несколько несовместимых масштабов. Оставлена прежняя маска"
    ) in notes


def test_check_plan_masks_reports_truncated_review_list() -> None:
    data: dict[str, object] = {
        "page": 7,
        "status": "ok",
        "sheet": {"kind": "vertical"},
        "diagnostics": {
            "view_profiles": {
                "1": {"review_truncated": False},
                "2": {"review_truncated": True, "source": "single_raster"},
            }
        },
    }
    page = MonolithPageFile.model_validate(data)
    _, notes = check_plan_masks(page, None)
    assert [note for note in notes if "спорных участков" in note] == [
        "Список спорных участков неполный: вид 7.2. Сверьте контур плиты с исходным PDF"
    ]
    # Признак только читается: дамп страницы (он идёт в SHA и файлы) не меняется.
    plain = MonolithPageFile.model_validate({**data, "diagnostics": {}})
    assert MonolithPageFile.model_validate(data).model_dump_json() == plain.model_dump_json()


@pytest.mark.parametrize("diagnostics", [{}, {"view_profiles": {}}, {"view_profiles": {"1": {}}}])
def test_check_plan_masks_reads_old_view_profiles(diagnostics: dict[str, object]) -> None:
    page = MonolithPageFile.model_validate(
        {"page": 1, "status": "ok", "sheet": {}, "diagnostics": diagnostics}
    )
    _, notes = check_plan_masks(page, None)
    assert not any("спорных участков" in note for note in notes)


@pytest.mark.parametrize(
    "note",
    [
        "Вид не построен: обвести вручную, согласовано с ГИПом",
        "Вид не построен: край плиты не замкнут, дорисовать по КЖ",
        "Проверьте оси отдельных видов: ось 5 сдвинута на 300",
        "Не найден устойчивый замкнутый периметр плиты у оси 7: край по КЖ-12",
        "Два шага штриховки на листе: стены только у лестницы",
        "Вне сетки корпуса: 3, в сборку не включены. Это пристройка, согласовано",
        "Список спорных участков неполный: вид 7.1. Контур сверен, замечаний нет",
        "Капители прочитаны не полностью: вид 7.2, взять 450 мм",
        "Марки осей без своей линии: вид 7.1: 5п. В сетку не вошли, ось пристройки",
        "Проверьте марки осей: вид 7.1: 5п на самом деле ось 6п",
        "На виде марки нескольких корпусов: вид 7.1. Верные — корпуса 2",
        "Масштаб не подтверждён при повторной проверке: взять 1:100. Оставлена прежняя маска",
    ],
)
def test_human_addition_to_an_engine_note_is_not_recomputed(note: str) -> None:
    assert not is_recomputed_note(note)


def test_note_of_a_skipped_view_is_recomputed() -> None:
    page = _make_page(elements=[])
    skipped = {"2": ":".join(list(_VIEW_REASONS)[:2]), "3": "new_code"}
    merged = {**page.diagnostics.model_dump(), "view_skipped": skipped}
    page.diagnostics = MonolithDiagnosticsFile.model_validate(merged)
    notes = [n for n in check_plan_masks(page, None)[1] if n.endswith("Остальные планы готовы")]
    assert len(notes) == 2
    assert all(is_recomputed_note(note) for note in notes)
    assert not is_recomputed_note(f"{notes[0]}, обвести вручную")


def test_every_recomputed_note_is_recognized_whole() -> None:
    """Каждая форма, которую пишет сборка, снимается при новом разборе."""
    marks = [f"{i}п" for i in range(1, 41)]
    warnings = [
        "1/А: повтор подписи, выбран ряд у края плана",
        "5п: разные центры одноимённых марок",
        "6п: вынос без подтверждающей линии, марка исключена",
        "7п: линия и центр расходятся на 12.50 pt",
    ]
    axes = {"x_pt": {"1п": 1.0}, "y_pt": {"Ап": 1.0}, "rotation_deg": 0}
    grid = {"axes": axes, "building_axes": {}, "multi_building": True}
    view: dict[str, object] = {"roi": 1, "bounds_norm": [0, 0, 1, 1], **grid}
    crowded = {**view, "roi": 2, "mark_grid": {"loose_marks": marks}}
    profiles = {"1": {"review_truncated": True, "capital_note": "capital_geometry: h=450"}}
    cases: list[dict[str, object]] = [
        {"line_warning": "unstable_perimeter", "view_profiles": profiles},
        {"mixed_hatch_step": True},
        {
            "region_candidates": [
                {**view, "mark_grid": {"loose_marks": marks[:2]}, "marker_warnings": warnings},
                {**crowded, "marker_warnings": warnings * 3},
            ]
        },
        *({"view_fallback": code} for code in [*_VIEW_REASONS, "new_code"]),
        *({"protected_scale_rejection": code} for code in [*_VIEW_REASONS, "new_code"]),
    ]
    written = {VIEW_AXES_NOTE, "Вне сетки корпуса: 3, в сборку не включены"}
    for diagnostics in cases:
        page = _make_page(elements=[])
        merged = {**page.diagnostics.model_dump(), **diagnostics}
        page.diagnostics = MonolithDiagnosticsFile.model_validate(merged)
        written.update(check_plan_masks(page, None)[1])
    heads = (
        "Масштаб не подтверждён при повторной проверке",
        "Вне сетки корпуса",
        "Список спорных участков неполный",
        "Капители прочитаны не полностью",
        "Два шага штриховки на листе",
        "Марки осей без своей линии",
        "Проверьте марки осей",
        "На виде марки нескольких корпусов",
        "Проверьте оси отдельных видов",
        "Не найден устойчивый замкнутый периметр плиты",
        "Вид не построен: ",
    )
    recomputed = {note for note in written if note.startswith(heads)}
    assert {head for head in heads if any(n.startswith(head) for n in recomputed)} == set(heads)
    assert not [note for note in recomputed if not is_recomputed_note(note)]
    assert not is_recomputed_note("Масштаб не подтверждён")
