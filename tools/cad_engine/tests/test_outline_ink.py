"""Контроль по исходным пикселям PDF. Штрих не является принятым материалом."""

import gc
import hashlib
import weakref
from pathlib import Path
from typing import NoReturn

import numpy as np
import outline_ink
import pymupdf
import pytest
from cad_monolith import plan_masks
from cad_monolith.params import load_params
from cad_monolith.plan_masks import MaskProfile
from monolith_view_masks import View
from numpy.typing import NDArray
from outline_control import fixture
from outline_ink import (
    GAP,
    OTHER_OVER_FILL,
    SOURCE_GAP,
    _gap_sources,
    _supported_tile_colorspace,
    _visible_overlay,
    _white_rects,
    classify,
    envelopes,
    inspect_page,
    registered_tiles,
)
from outline_ring_paths import COLOR_OVER_FILL
from outline_strokes import FILL, INK
from PIL import Image
from shapely import Polygon


def test_render_slice_keeps_its_pixmap_alive() -> None:
    pix = pymupdf.Pixmap(pymupdf.csRGB, (0, 0, 8, 8))
    pix.clear_with(123)
    owner = weakref.ref(pix)
    buf = memoryview(outline_ink._RenderBuffer(pix))
    view = np.frombuffer(buf, dtype=np.uint8)[::3]
    del pix, buf
    gc.collect()
    assert owner() is not None and not view.flags.writeable
    assert np.all(view == 123)
    del view
    gc.collect()
    assert owner() is None


def test_index_runs_preserve_repeated_and_skipped_samples() -> None:
    indices = np.array([4, 5, 6, 6, 7, 9, 10, 10], dtype=np.intp)
    values = np.arange(12)
    actual = np.full_like(indices, -1)
    for dst, src in outline_ink._runs(indices):
        actual[dst] = values[src]
    np.testing.assert_array_equal(actual, values[indices])
    assert not outline_ink._runs(indices[:0])
    assert len(outline_ink._runs(np.zeros(64, dtype=np.intp))) == 64
    assert not outline_ink._runs(np.zeros(65, dtype=np.intp))


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
@pytest.mark.parametrize("white", [True, False])
def test_fractional_joint_keeps_native_edge(rotation: int, white: bool) -> None:
    with pymupdf.open() as doc:
        page = doc.new_page(width=240, height=140)
        left = np.full((200, 200), 222, dtype=np.uint8)
        left[32:112, -1] = 255 if white else 222
        left[100:120, 45:54] = 0
        for start, stop, pixels in (
            (10.2, 110.4, left),
            (110.4, 210.4, np.full_like(left, 217)),
        ):
            source = np.rot90(pixels, -rotation // 90)
            page.insert_image(
                (start, 10, stop, 110),
                pixmap=pymupdf.Pixmap(
                    pymupdf.csGRAY, 200, 200, source.tobytes(), False
                ),
                rotate=rotation,
                keep_proportion=False,
            )
        rgb, rate, _ = registered_tiles(doc, page, (0, 0, 240, 140))
        assert rate == pytest.approx(2)
        assert np.all(rgb[60:120, 220] == (255 if white else 222))
        assert np.all(rgb[60:120, 221] == 217)
        assert np.all(rgb[125:135, 69] == 0)
        codes = classify(rgb, rgb, MaskProfile(), 5, [])
        assert codes[100, 220] == (GAP if white else FILL)
        (shape,) = envelopes(codes)
        assert len(shape.interiors) == 1 + int(white)


def test_ink_rejects_overlapping_images() -> None:
    with pymupdf.open() as doc:
        page = doc.new_page(width=240, height=140)
        for x in (10, 109):
            page.insert_image(
                (x, 0, x + 100, 100),
                pixmap=pymupdf.Pixmap(pymupdf.csGRAY, 200, 200, bytes(40000), False),
            )
        with pytest.raises(ValueError, match="overlapping_ink_tiles"):
            registered_tiles(doc, page, (0, 0, 240, 140))


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
@pytest.mark.parametrize("side", ["left", "right", "both", "ink", "border"])
def test_white_rect_uses_original_pixel_bounds(rotation: int, side: str) -> None:
    win = (0.0, 0.0, 240.0, 140.0)
    with pymupdf.open() as doc:
        page = doc.new_page(width=240, height=140)
        left = np.full((200, 200), 222, dtype=np.uint8)
        right = left.copy()
        if side in {"left", "both"}:
            left[60:140, -1] = 255
        if side in {"right", "both", "border"}:
            right[60:140, 0] = 255
        if side == "ink":
            right[60:140, 0] = 0
        if side == "border":
            right[60:140, 1] = 0
        joint = 110.8125
        for start, end, data in (
            (10.625, joint, left),
            (joint, joint + 100, right),
        ):
            pixels = np.rot90(data, -rotation // 90)
            page.insert_image(
                (start, 10, end, 110),
                pixmap=pymupdf.Pixmap(
                    pymupdf.csGRAY, 200, 200, pixels.tobytes(), False
                ),
                rotate=rotation,
                keep_proportion=False,
            )
        page.set_rotation(rotation)
        rgb, rate, _ = registered_tiles(doc, page, win)
        top = _visible_overlay(page, win, rate, rgb)
        assert top is rgb
        codes = classify(rgb, top, MaskProfile(), 5, [])
        parts = envelopes(codes)
        found = _white_rects(page, win, rate, rgb, codes, parts)
        if side in {"both", "ink", "border"}:
            assert not found
            return
        (hit,) = found
        assert hit["part"] == 0 and hit["ring"] == 1
        x, u = (
            (joint - 100.1875 / 200, joint) if side == "left" else (joint, joint + 0.5)
        )
        assert hit["bounds_pt"] == pytest.approx((x, 40, u, 80), abs=1e-8)
        assert parts[0].interiors[0].bounds[0] / rate != x


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_reflected_tile_and_partial_window(rotation: int) -> None:
    with pymupdf.open() as doc:
        page = doc.new_page(width=240, height=140)
        pixels = np.full((200, 300), 220, dtype=np.uint8)
        pixels[80:100, 120:121] = 255
        pixels[52:70, 180:185] = 0
        source = np.rot90(pixels, -rotation // 90)
        page.insert_image(
            (10, 10, 160, 110),
            pixmap=pymupdf.Pixmap(
                pymupdf.csGRAY,
                source.shape[1],
                source.shape[0],
                source.tobytes(),
                False,
            ),
            rotate=rotation,
            keep_proportion=False,
        )
        (xref,) = page.get_contents()
        doc.update_stream(xref, b"q -1 0 0 1 170 0 cm " + doc.xref_stream(xref) + b" Q")
        page = doc.reload_page(page)
        win = (40.0, 30.0, 110.0, 70.0)
        rgb, rate, _ = registered_tiles(doc, page, win)
        assert rate == 2
        np.testing.assert_array_equal(rgb[:, :, 0], pixels[40:120, ::-1][:, 60:200])


def test_reject_oversized_canvas_and_native_density() -> None:
    with pymupdf.open() as doc:
        page = doc.new_page(width=240, height=140)
        page.insert_image(
            (0, 0, 100, 100),
            pixmap=pymupdf.Pixmap(pymupdf.csGRAY, 200, 200, bytes(40000), False),
        )
        with pytest.raises(ValueError, match="ink_extent_budget"):
            registered_tiles(doc, page, (0, 0, 7000, 7000))
        page.insert_image(
            (100, 0, 200, 100),
            pixmap=pymupdf.Pixmap(pymupdf.csGRAY, 500, 500, bytes(250000), False),
        )
        with pytest.raises(ValueError, match="ink_tile_budget"):
            registered_tiles(doc, page, (0, 0, 240, 140))


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
@pytest.mark.parametrize("offset", [0.09, 0.125, 0.25, 0.55])
@pytest.mark.parametrize("overlay", [False, True])
def test_joint_with_optional_overlay(
    rotation: int, offset: float, overlay: bool
) -> None:
    win = (0.0, 0.0, 240.0, 140.0)
    with pymupdf.open() as doc:
        page = doc.new_page(width=240, height=140)
        left = np.full((200, 200), 222, dtype=np.uint8)
        right = left.copy()
        right[32:112, 0] = 255
        joint = 110.2 + offset
        for start, stop, data in (
            (10 + offset, joint, left),
            (joint, joint + 100, right),
        ):
            page.insert_image(
                (start, 10, stop, 110),
                pixmap=pymupdf.Pixmap(pymupdf.csGRAY, 200, 200, data.tobytes(), False),
                keep_proportion=False,
            )
        if overlay:
            page.draw_rect((60, 25, 75, 38), color=None, fill=(1, 1, 1))
        page.set_rotation(rotation)
        rgb, rate, _ = registered_tiles(doc, page, win)
        top = _visible_overlay(page, win, rate, rgb)
        codes = classify(rgb, top, MaskProfile(), 5, [])
        assert top.shape == rgb.shape
        assert (top is rgb) != overlay
        assert codes[60, 130] == (0 if overlay else FILL)
        native_white = rgb[40:140, 212:228, 0] == 255
        assert native_white.sum() == 80
        gaps = codes[40:140, 212:228] == GAP
        assert np.all(gaps[native_white])
        np.testing.assert_array_equal(gaps, native_white)


def test_ink_rejects_cmyk_colorspace() -> None:
    with pymupdf.open() as doc:
        page = doc.new_page(width=240, height=140)
        page.insert_image(
            (10, 10, 110, 110),
            pixmap=pymupdf.Pixmap(pymupdf.csCMYK, 200, 200, bytes(160000), False),
        )
        with pytest.raises(ValueError, match="unsupported_ink_tile"):
            registered_tiles(doc, page, (0, 0, 240, 140))


def test_clip_still_requires_full_render() -> None:
    win = (0.0, 0.0, 240.0, 140.0)
    with pymupdf.open() as doc:
        page = doc.new_page(width=240, height=140)
        page.insert_image(
            (10, 10, 110, 110),
            pixmap=pymupdf.Pixmap(
                pymupdf.csGRAY, 200, 200, bytes([222]) * 40000, False
            ),
        )
        (xref,) = page.get_contents()
        doc.update_stream(xref, b"q 0 0 60 140 re W n " + doc.xref_stream(xref) + b" Q")
        page = doc.reload_page(page)
        rgb, rate, _ = registered_tiles(doc, page, win)
        visible = _visible_overlay(page, win, rate, rgb)
        assert np.all(rgb[100, 160] == 222)
        codes = classify(rgb, visible, MaskProfile(), 5, [])
        assert codes[100, 60] == FILL
        assert codes[100, 160] == 0


def test_ink_accepts_rgb_icc_and_rejects_alpha_mask_and_mismatched_components() -> None:
    assert _supported_tile_colorspace({"colorspace": 1, "cs-name": "DeviceGray"})
    assert _supported_tile_colorspace({"colorspace": 3, "cs-name": "DeviceRGB"})
    assert _supported_tile_colorspace(
        {"colorspace": 1, "cs-name": "ICCBased(Gray,sGray)"}
    )
    assert _supported_tile_colorspace(
        {"colorspace": 3, "cs-name": "ICCBased(RGB,sRGB)"}
    )
    assert not _supported_tile_colorspace({"colorspace": 1, "cs-name": "DeviceRGB"})
    assert not _supported_tile_colorspace({"colorspace": 3, "cs-name": "DeviceGray"})
    assert not _supported_tile_colorspace(
        {"colorspace": 3, "cs-name": "ICCBased(Gray,sGray)"}
    )

    with pymupdf.open() as doc:
        page = doc.new_page(width=240, height=140)
        rgb = np.full((200, 200, 3), 220, dtype=np.uint8)
        rgb[50:70, 50:70] = [10, 20, 30]
        page.insert_image(
            (10, 10, 110, 110),
            pixmap=pymupdf.Pixmap(pymupdf.csRGB, 200, 200, rgb.tobytes(), False),
        )
        loaded, rate, _ = registered_tiles(doc, page, (0, 0, 240, 140))
        assert rate == pytest.approx(2)
        assert tuple(loaded[75, 75]) == (10, 20, 30)

    with pymupdf.open() as doc:
        page = doc.new_page(width=240, height=140)
        page.insert_image(
            (10, 10, 110, 110),
            pixmap=pymupdf.Pixmap(pymupdf.csGRAY, 200, 200, bytes(80000), True),
        )
        with pytest.raises(ValueError, match="unsupported_ink_tile"):
            registered_tiles(doc, page, (0, 0, 240, 140))


def test_ink_does_not_absorb_colored_lines_exclusions_or_white_overlay() -> None:
    rgb = np.full((48, 80, 3), 218, dtype=np.uint8)
    rgb[:, 15] = 30
    rgb[:, 29] = [120, 30, 30]
    rgb[:, 42] = 255
    visible = rgb.copy()
    visible[18:21, 15:23] = 255
    codes = classify(rgb, visible, MaskProfile(), 5, [(61, 0, 62, 48)])
    assert codes[12, 15] == INK
    assert np.all(codes[18:21, 15:23] == GAP)
    assert np.all(codes[:, [29, 42]] == GAP)
    assert not codes[:, 61].any()
    assert len(envelopes(codes)) == 4


def test_gap_sources_separate_color_on_fill_from_native_pixels() -> None:
    rgb = np.full((48, 80, 3), 218, dtype=np.uint8)
    rgb[:, 8] = 255
    rgb[:, 16] = [125, 165, 235]
    rgb[:, 24] = 0
    top = rgb.copy()
    top[:, [8, 32, 48]] = [125, 165, 235]
    top[:, 40] = 255
    profile = MaskProfile()
    codes = classify(rgb, top, profile, 5, [(48, 0, 49, 48)])
    original = codes.copy()
    sources = _gap_sources(codes, rgb, top, profile)
    np.testing.assert_array_equal(codes, original)
    np.testing.assert_array_equal(sources != 0, original == GAP)
    assert np.all(sources[:, [8, 16]] == SOURCE_GAP)
    assert np.all(sources[:, 32] == COLOR_OVER_FILL)
    assert np.all(sources[:, 40] == OTHER_OVER_FILL)
    assert np.all(codes[:, 24] == INK)
    assert not sources[:, [24, 48]].any()


def dense_plan() -> tuple[bytes, View]:
    _, view, _ = fixture(100, "gray", 200)
    step = 6000 / (100 * 25.4 / 72)
    side = round(4 * step)
    pixels = np.full((2 * side, 2 * side), 255, dtype=np.uint8)
    pixels[96:-96, 96:-96] = 222
    pixels[190:1110:5, 150:1150:5] = 0
    pixels[500:660, 700] = 255
    pixels[300:450, 350:520] = 255
    with pymupdf.open() as doc:
        page = doc.new_page(width=side, height=side)
        for i, tile in enumerate(np.split(pixels, 2, axis=1)):
            page.insert_image(
                (i * side / 2, 0, (i + 1) * side / 2, side),
                pixmap=pymupdf.Pixmap(
                    pymupdf.csGRAY, side, side * 2, tile.tobytes(), False
                ),
            )
        for mid in (1.5, 2.5):
            page.insert_text((step * mid - 9, 15), "6000", fontsize=8)
            page.insert_text((15, step * mid + 9), "6000", fontsize=8, rotate=90)
        return doc.tobytes(deflate=True), view


@pytest.fixture
def refused_outline(monkeypatch: pytest.MonkeyPatch) -> None:
    """Отказ движка задан явно: v0.17 очищает контур, заготовка в предел не упирается."""

    # Только ссылка plan_masks: у запасного разбора своя, он идёт настоящим кодом.
    def refuse(*args: object, **kwargs: object) -> NoReturn:
        raise ValueError("raster_component_budget")

    monkeypatch.setattr(plan_masks, "_mask_to_polygons", refuse)


@pytest.mark.usefixtures("refused_outline")
def test_dense_replay_preserves_hold_and_one_pixel_opening(tmp_path: Path) -> None:
    raw, view = dense_plan()
    with pymupdf.open(stream=raw, filetype="pdf") as doc:
        row = inspect_page(
            doc, doc[0], load_params(None), [view], [], "horizontal", tmp_path
        )
    assert row["hold"] == "raster_component_budget" and "elements" not in row
    review = row["review"]
    assert isinstance(review, dict)
    (rings,) = review["envelopes_px"]
    shape = Polygon(rings[0], rings[1:])
    assert len(shape.interiors) == 2
    assert shape.area == (1360 - 192) ** 2 - 150 * 170 - 160
    path = tmp_path / review["map"]
    assert hashlib.sha256(path.read_bytes()).hexdigest() == review["map_sha256"]
    with Image.open(path) as image:
        codes = np.asarray(image)
        assert np.all(codes[500:660, 700] == GAP)
        assert codes[190, 150] == INK
        assert np.count_nonzero(codes == FILL) == review["fill_px"]


def test_unconfirmed_axes_produce_no_preview(tmp_path: Path) -> None:
    raw, view = dense_plan()
    view["line_confirmed_marks"] = []
    with pymupdf.open(stream=raw, filetype="pdf") as doc:
        row = inspect_page(
            doc, doc[0], load_params(None), [view], [], "horizontal", tmp_path
        )
    assert row == {"hold": "missing_axis_line"}
    assert not list(tmp_path.iterdir())


@pytest.mark.usefixtures("refused_outline")
@pytest.mark.parametrize(
    ("limit", "reason"),
    [("MAX_RINGS", "ink_ring_budget"), ("MAX_VERTICES", "ink_vertex_budget")],
)
def test_map_without_geometry_keeps_both_limits(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, limit: str, reason: str
) -> None:
    raw, view = dense_plan()
    monkeypatch.setattr(outline_ink, limit, 2)
    with pymupdf.open(stream=raw, filetype="pdf") as doc:
        row = inspect_page(
            doc, doc[0], load_params(None), [view], [], "horizontal", tmp_path
        )
    assert row["hold"] == "raster_component_budget"
    assert row["review_hold"] == reason
    assert "review" not in row and "elements" not in row
    info = row["map_only"]
    assert isinstance(info, dict) and "envelopes_px" not in info
    image_path = tmp_path / info["map"]
    assert hashlib.sha256(image_path.read_bytes()).hexdigest() == info["map_sha256"]
    with Image.open(image_path) as image:
        codes = np.asarray(image)
        assert np.all(codes[500:660, 700] == GAP)
        assert np.count_nonzero(codes == INK) == info["uncertain_ink_px"]
    sources = info["gap_sources"]
    path = tmp_path / sources["map"]
    assert hashlib.sha256(path.read_bytes()).hexdigest() == sources["map_sha256"]
    with Image.open(path) as image:
        np.testing.assert_array_equal(np.asarray(image) == SOURCE_GAP, codes == GAP)
    assert sources["source_gap_px"] == info["preserved_gap_px"]
    assert sources["color_over_fill_px"] == sources["other_over_fill_px"] == 0


@pytest.mark.usefixtures("refused_outline")
@pytest.mark.parametrize("size", [8, 20])
def test_text_alternative_keeps_map_only_and_source_pdf(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, size: int
) -> None:
    raw, view = dense_plan()
    monkeypatch.setattr(outline_ink, "MAX_RINGS", 4)
    with pymupdf.open(stream=raw, filetype="pdf") as doc:
        page = doc[0]
        page.insert_text((60, 75), "ABCDEFGH", fontsize=size, color=(0.1, 0.4, 0.9))
        before = doc.tobytes(no_new_id=True)
        row = inspect_page(
            doc, page, load_params(None), [view], [], "horizontal", tmp_path
        )
        assert doc.tobytes(no_new_id=True) == before
    assert row["hold"] == "raster_component_budget"
    assert row["review_hold"] == "ink_ring_budget"
    assert "review" not in row and "elements" not in row
    base = row["map_only"]
    alt = row["text_alternative"]
    assert isinstance(base, dict) and isinstance(alt, dict)
    assert "envelopes_px" not in base and alt["review_only"] is True
    assert alt["path_review"] == {
        "review_only": True,
        "counts": {"other": 2},
        "matches": [],
    }
    path = tmp_path / alt["map"]
    assert hashlib.sha256(path.read_bytes()).hexdigest() == alt["map_sha256"]
    with Image.open(path) as image:
        delta = np.asarray(image)
    with Image.open(tmp_path / base["map"]) as image:
        codes = np.asarray(image)
    with Image.open(tmp_path / base["gap_sources"]["map"]) as image:
        np.testing.assert_array_equal(delta == 1, np.asarray(image) == COLOR_OVER_FILL)
    assert np.count_nonzero(delta) == alt["restored_px"] > 0
    assert np.count_nonzero(delta == 2) == alt["outside_gaps_px"]
    assert bool(alt["outside_gaps_px"]) == (size == 20)
    assert np.all(codes[delta == 1] == GAP)
    assert np.all(codes[delta == 2] == 0)
    (rings,) = alt["envelopes_px"]
    shape = Polygon(rings[0], rings[1:])
    assert {r.bounds for r in shape.interiors} == {
        (350, 300, 520, 450),
        (700, 500, 701, 660),
    }


def _text_plan(doc: pymupdf.Document, density: int) -> pymupdf.Page:
    page = doc.new_page(width=240, height=140)
    pixels = np.full((100 * density, 200 * density), 222, dtype=np.uint8)
    pixels[20 * density : 60 * density, 80 * density] = 255
    pixels[70 * density, 20 * density] = 0
    page.insert_image(
        (10, 10, 210, 110),
        pixmap=pymupdf.Pixmap(
            pymupdf.csGRAY, 200 * density, 100 * density, pixels.tobytes(), False
        ),
    )
    page.draw_line((50, 30), (50, 70), color=(1, 1, 1), width=0.5)
    page.draw_line((70, 30), (70, 70), color=(0.1, 0.4, 0.9), width=0.5)
    page.insert_text((30, 55), "888888888888888888", fontsize=8, color=(0.1, 0.4, 0.9))
    return page


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
@pytest.mark.parametrize("density", [2, 3, 4])
def test_text_delta_preserves_lines_and_native_gap(rotation: int, density: int) -> None:
    win = (5.0, 10.0, 225.0, 120.0)
    with pymupdf.open() as doc:
        page = _text_plan(doc, density)
        page.set_rotation(rotation)
        tiles, rate, _ = registered_tiles(doc, page, win)
        top = _visible_overlay(page, win, rate, tiles)
        codes, indices = outline_ink._classify(
            tiles, top, MaskProfile(), 5, [(0, 0, 30 * density, 100 * density)]
        )
        assert indices is not None and np.all(indices % codes.shape[1] >= 30 * density)
        sources = _gap_sources(codes, tiles, top, MaskProfile())
        samples = outline_ink._ColorSamples(
            indices, tiles.reshape(-1, 3)[indices], top.reshape(-1, 3)[indices]
        )
        delta = outline_ink._text_delta(doc, page, win, rate, samples, codes.shape)
        assert 0 < np.count_nonzero(delta) < len(indices)
        assert np.all(sources[(delta != 0) & (codes == GAP)] == COLOR_OVER_FILL)
        assert not delta[:, : 30 * density].any()
        for x in (45, 65, 85):
            assert not delta[:, x * density].any()
        assert np.all(codes[20 * density : 60 * density, 85 * density] == GAP)


@pytest.mark.parametrize(
    "limit", ["MAX_TEXT_SAMPLES", "MAX_TEXT_BOXES", "MAX_TEXT_COMPARISONS", "MAX_RINGS"]
)
def test_text_budget_keeps_original_evidence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, limit: str
) -> None:
    monkeypatch.setattr(outline_ink, "MAX_RINGS", 1)
    monkeypatch.setattr(outline_ink, limit, 0)
    with pymupdf.open() as doc:
        page = _text_plan(doc, 2)
        result = outline_ink._inspect(
            doc,
            page,
            load_params(None),
            (0, 0, 240, 140),
            [],
            35.28,
            tmp_path / "a.png",
        )
    assert result["review_hold"] == "ink_ring_budget"
    reason = "ink_ring_budget" if limit == "MAX_RINGS" else "ink_text_budget"
    assert result["text_alternative"] == {"hold": reason}
    assert sorted(p.name for p in tmp_path.iterdir()) == ["a.gaps.png", "a.png"]


@pytest.mark.parametrize("phase", ["copy", "redact"])
def test_text_alternative_rejects_graphics_changes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, phase: str
) -> None:
    monkeypatch.setattr(outline_ink, "MAX_RINGS", 3)
    original = pymupdf.Page.get_bboxlog
    with pymupdf.open() as doc:
        page = _text_plan(doc, 2)

        def altered(target: pymupdf.Page) -> list[tuple[str, tuple[float, ...]]]:
            log = list(original(target))
            if target.parent is not doc and (
                phase == "copy" or all("text" not in kind for kind, _ in log)
            ):
                log.pop(0)
            return log

        monkeypatch.setattr(pymupdf.Page, "get_bboxlog", altered)
        result = outline_ink._inspect(
            doc,
            page,
            load_params(None),
            (0, 0, 240, 140),
            [],
            35.28,
            tmp_path / "a.png",
        )
    reason = "ink_page_copy_changed" if phase == "copy" else "ink_graphics_changed"
    assert result["text_alternative"] == {"hold": reason}
    assert not (tmp_path / "a.text.png").exists()


@pytest.mark.parametrize("phase", ["copy", "redact"])
def test_text_alternative_requires_exact_rgb(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, phase: str
) -> None:
    monkeypatch.setattr(outline_ink, "MAX_RINGS", 3)
    render = outline_ink._render
    with pymupdf.open() as doc:
        page = _text_plan(doc, 2)

        def altered(
            target: pymupdf.Page,
            win: tuple[float, float, float, float],
            rate: float,
            h: int,
            w: int,
        ) -> NDArray[np.uint8]:
            rgb = render(target, win, rate, h, w)
            if target.parent is not doc and (
                phase == "copy" or not target.get_texttrace()
            ):
                rgb = rgb.copy()
                rgb[:, :, 0] ^= 1
            return rgb

        monkeypatch.setattr(outline_ink, "_render", altered)
        result = outline_ink._inspect(
            doc,
            page,
            load_params(None),
            (0, 0, 240, 140),
            [],
            35.28,
            tmp_path / "a.png",
        )
    reason = "ink_page_copy_changed" if phase == "copy" else "no_matching_text_pixels"
    assert result["text_alternative"] == {"hold": reason}
    assert not (tmp_path / "a.text.png").exists()


@pytest.mark.parametrize("limit", [4, 5, 6])
def test_color_budget_across_strips_excludes_forbidden_pixels(
    monkeypatch: pytest.MonkeyPatch, limit: int
) -> None:
    monkeypatch.setattr(outline_ink, "MAX_TEXT_SAMPLES", limit)
    tiles = np.full((300, 64, 3), 221, dtype=np.uint8)
    tiles[128, 30] = 255
    tiles[255, 40] = 0
    top = tiles.copy()
    top[127:129, 10:12] = [50, 90, 233]
    top[256, 20] = [50, 90, 233]
    top[128, 30] = [50, 90, 233]
    top[:, 40:45] = [50, 90, 233]
    top[257, 20] = 255
    codes, indices = outline_ink._classify(
        tiles, top, MaskProfile(), 5, [(40, 0, 45, 300)]
    )
    assert not codes[:, 40:45].any()
    assert codes[128, 30] == codes[257, 20] == GAP
    if limit < 5:
        assert indices is None
    else:
        np.testing.assert_array_equal(
            indices,
            [127 * 64 + 10, 127 * 64 + 11, 128 * 64 + 10, 128 * 64 + 11, 256 * 64 + 20],
        )


@pytest.mark.usefixtures("refused_outline")
def test_color_outside_text_cannot_supply_an_alternative(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    raw, view = dense_plan()
    monkeypatch.setattr(outline_ink, "MAX_RINGS", 3)
    with pymupdf.open(stream=raw, filetype="pdf") as doc:
        page = doc[0]
        page.draw_line((60, 75), (250, 75), color=(0.1, 0.4, 0.9), width=0.5)
        row = inspect_page(
            doc, page, load_params(None), [view], [], "horizontal", tmp_path
        )
    assert row["text_alternative"] == {"hold": "no_color_under_text"}
    assert row["review_hold"] == "ink_ring_budget"
    assert "map_only" in row and "review" not in row
    assert not list(tmp_path.glob("*.text.png"))
