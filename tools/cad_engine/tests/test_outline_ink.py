"""Контроль по исходным пикселям PDF. Штрих не является принятым материалом."""

import hashlib
from pathlib import Path

import numpy as np
import pymupdf
import pytest
from cad_monolith.params import load_params
from cad_monolith.plan_masks import MaskProfile
from monolith_view_masks import View
from outline_control import fixture
from outline_ink import (
    FILL,
    GAP,
    INK,
    _supported_tile_colorspace,
    classify,
    envelopes,
    inspect_page,
    registered_tiles,
)
from PIL import Image
from shapely import Polygon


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


def test_ink_rejects_cmyk_colorspace() -> None:
    with pymupdf.open() as doc:
        page = doc.new_page(width=240, height=140)
        page.insert_image(
            (10, 10, 110, 110),
            pixmap=pymupdf.Pixmap(pymupdf.csCMYK, 200, 200, bytes(160000), False),
        )
        with pytest.raises(ValueError, match="unsupported_ink_tile"):
            registered_tiles(doc, page, (0, 0, 240, 140))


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
