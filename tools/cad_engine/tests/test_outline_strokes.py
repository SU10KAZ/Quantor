"""Тёмная полоса остаётся спорной даже при точном адресе исходного пикселя."""

import hashlib
from pathlib import Path

import numpy as np
import outline_ink
import outline_strokes
import pymupdf
import pytest
from cad_monolith.params import load_params
from outline_ink import GAP, _inspect, _stroke_review, envelopes
from outline_strokes import FILL, INK, owners, survey
from PIL import Image
from shapely import Polygon, box


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
@pytest.mark.parametrize("density", [2, 3, 4])
@pytest.mark.parametrize("overlay", [False, True])
def test_dark_strip_is_an_alternative_with_original_bounds(
    tmp_path: Path, rotation: int, density: int, overlay: bool
) -> None:
    joint = 110.8125
    side = density * 100
    with pymupdf.open() as doc:
        page = doc.new_page(width=240, height=140)
        for i, (start, end) in enumerate(((10.625, joint), (joint, joint + 100))):
            tile = np.full((side, side), 220, dtype=np.uint8)
            if i:
                tile[30 * density : 70 * density, 0] = 0
            else:
                tile[10 * density : 20 * density, 10 * density : 30 * density] = 255
            pixels = np.rot90(tile, -rotation // 90)
            page.insert_image(
                (start, 10, end, 110),
                pixmap=pymupdf.Pixmap(
                    pymupdf.csGRAY, side, side, pixels.tobytes(), False
                ),
                rotate=rotation,
                keep_proportion=False,
            )
        if overlay:
            page.insert_text((32, 90), "A")
        page.set_rotation(rotation)
        path = tmp_path / "ink.png"
        result = _inspect(
            doc, page, load_params(None), (0, 0, 240, 140), [], 35.28, path
        )
    assert result["map_sha256"] == hashlib.sha256(path.read_bytes()).hexdigest()
    review = result["stroke_review"]
    assert isinstance(review, dict)
    (candidate,) = review["alternatives"]
    assert candidate["part"] == 0
    source = candidate["source"]
    if overlay:
        assert source is None
    else:
        assert source["bounds_pt"] == pytest.approx(
            (joint, 40, joint + 1 / density, 80)
        )
        assert source["xref"] > 0
    x, y, u, v = candidate["bounds_px"]
    with Image.open(path) as image:
        codes = np.asarray(image)
        assert np.all(codes[y:v, x:u] == INK)
        assert np.count_nonzero(codes == INK) == (u - x) * (v - y) == density * 40
    parts = result["envelopes_px"]
    assert isinstance(parts, list)
    (rings,) = parts
    base = Polygon(rings[0], rings[1:])
    assert len(base.interiors) == 1
    alternate = base.difference(box(x, y, u, v))
    assert isinstance(alternate, Polygon) and len(alternate.interiors) == 2
    assert base.area - alternate.area == density * 40


@pytest.mark.parametrize("rotation", range(4))
@pytest.mark.parametrize("width", [1, 2, 4])
def test_dense_patterns_do_not_become_individual_slots(
    rotation: int, width: int
) -> None:
    codes = np.full((240, 520), FILL, dtype=np.uint8)
    for x in (20, 92, 164):
        codes[40 : 40 + width, x : x + 36] = INK
    for y in range(90, 140, 8):
        codes[y : y + width, 80:124] = INK
    codes[80:160, 300 : 300 + width] = INK
    codes[100, 370:420] = INK
    codes[101, 371] = GAP
    codes[190:235, 460] = INK
    codes[200, 190:226] = INK
    codes[193, 205] = 0
    image = np.rot90(codes, rotation)
    initial = image.copy()
    result = survey(image, 5, 1)
    assert result.aligned >= 3 and result.crowded >= 1 and result.clipped == 1
    (rect,) = result.isolated
    area = np.zeros_like(codes)
    area[80:160, 300 : 300 + width] = 1
    ys, xs = np.where(np.rot90(area, rotation))
    assert rect == (xs.min(), ys.min(), xs.max() + 1, ys.max() + 1)
    np.testing.assert_array_equal(image, initial)


def test_reject_crossings_and_diagonal_hatch() -> None:
    codes = np.full((180, 200), FILL, dtype=np.uint8)
    codes[20:160, 100] = INK
    codes[90, 40:160] = INK
    for i in range(0, 48, 8):
        np.fill_diagonal(codes[25:60, i : i + 35], INK)
    assert not survey(codes, 5, 8).isolated


def test_strip_crosses_scan_band_and_has_unique_parent() -> None:
    codes = np.full((540, 1024), FILL, dtype=np.uint8)
    codes[:, 400:430] = 0
    codes[255:258, 710:790] = INK
    result = survey(codes, 5, 2)
    assert result.isolated == [(710, 255, 790, 258)]
    parts = envelopes(codes)
    (owner,) = owners(parts, result.isolated)
    assert parts[owner].bounds[0] == 430
    with pytest.raises(ValueError, match="stroke_owner_mismatch"):
        owners(parts * 2, result.isolated)
    with pytest.raises(ValueError, match="stroke_owner_mismatch"):
        owners(parts, [(430, 50, 460, 51)])


@pytest.mark.parametrize(
    ("name", "reason"),
    [
        ("MAX_RUNS", "stroke_run_budget"),
        ("MAX_LONG_RUNS", "stroke_scan_budget"),
        ("MAX_CONTEXT_PIXELS", "stroke_context_budget"),
        ("MAX_RINGS", "stroke_review_budget"),
        ("MAX_VERTICES", "stroke_review_budget"),
    ],
)
def test_over_budget_never_returns_partial_alternatives(
    monkeypatch: pytest.MonkeyPatch, name: str, reason: str
) -> None:
    codes = np.full((180, 250), FILL, dtype=np.uint8)
    codes[[40, 100], 60:100] = INK
    parts = envelopes(codes)
    if name in {"MAX_RINGS", "MAX_VERTICES"}:
        monkeypatch.setattr(outline_ink, name, 2 if name == "MAX_RINGS" else 10)
    else:
        monkeypatch.setattr(outline_strokes, name, 1)
    result = _stroke_review(codes, 5, parts, [], (0, 0, 125, 90), 2)
    assert result == {"hold": reason}
    assert parts[0].area == codes.size
