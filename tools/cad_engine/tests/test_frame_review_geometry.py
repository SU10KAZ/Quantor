"""Контроль геометрии в нативных пикселях, без файлов проекта."""

import numpy as np
import pytest
from shapely import Polygon, box
from shapely.affinity import affine_transform

from frame_review import edges, holes
from frame_review.pixels import RGB, HoldError


def _edge() -> tuple[RGB, Polygon, Polygon]:
    rgb = np.full((160, 200, 3), 255, np.uint8)
    rgb[50:54] = 0
    rgb[54:] = 228
    rgb[96:141, 100] = 255
    shape = Polygon(
        [(10, 54), (190, 54), (190, 150), (10, 150)],
        [box(100, 96, 101, 141).exterior],
    )
    return rgb, shape, box(36, 33, 164, 72)


@pytest.mark.parametrize("turns", range(4))
@pytest.mark.parametrize("reverse", [True, False])
def test_edge_keeps_gap_and_connections(turns: int, reverse: bool) -> None:
    rgb, shape, frame = _edge()
    if reverse:
        shape = shape.reverse()
    for _ in range(turns):
        turn = [0, 1, -1, 0, 0, rgb.shape[1]]
        shape, frame = affine_transform(shape, turn), affine_transform(frame, turn)
        rgb = np.rot90(rgb)
    before = rgb.copy()
    trial, _ = edges.propose(rgb, shape, frame)
    assert trial.is_valid and trial.covers(shape)
    assert trial.symmetric_difference(shape).difference(frame).is_empty
    assert trial.area - shape.area == 4 * (128 - 6)
    assert trial.interiors[0].equals_exact(shape.interiors[0], 0)
    assert len(trial.interiors) == 1 and Polygon(trial.interiors[0]).area == 45
    assert np.array_equal(before, rgb)


@pytest.mark.parametrize(
    "issue",
    [
        "hole",
        "tile",
        "origin",
        "competing",
        "step",
        "fill",
        "gap",
        "other_side",
        "empty",
        "short",
        "density",
        "palette",
        "no_change",
        "partial",
    ],
)
def test_edge_veto(issue: str) -> None:
    rgb, shape, frame = _edge()
    if issue == "hole":
        shape = Polygon(shape.exterior, [box(96, 60, 105, 70).exterior])
    elif issue == "tile":
        frame = box(12, 30, 160, 80)
    elif issue == "origin":
        shape = Polygon([(50, 54), (190, 54), (190, 130), (10, 130), (10, 54)])
    elif issue == "competing":
        rgb[47] = 0
    elif issue == "step":
        rgb[46:54, 76:123] = 0
    elif issue == "fill":
        rgb[54:] = 255
    elif issue == "gap":
        rgb[50:54, 96] = 255
    elif issue == "other_side":
        rgb[:50] = 228
        rgb[54:] = 255
    elif issue == "empty":
        frame = Polygon()
    elif issue == "short":
        frame = box(80, 40, 90, 90)
    elif issue == "density":
        rgb[:] = ((np.indices(rgb.shape[:2]).sum(0) % 2) * 255)[:, :, None]
        frame = box(20, 20, 180, 130)
        shape = box(10, 54, 190, 150)
    elif issue == "palette":
        rgb[50:54] = 155
    elif issue == "no_change":
        shape = box(10, 50, 190, 150)
    elif issue == "partial":
        rgb[50:54, :42] = 255
    with pytest.raises(HoldError):
        edges.propose(rgb, shape, frame)


def _cut(w: int, h: int, ink: int) -> RGB:
    rgb = np.full((h + 64, w + 64, 3), 233, np.uint8)
    rgb[32 - ink : -32 + ink, 32 - ink : -32 + ink] = 0
    rgb[32:-32, 32:-32] = 255
    return rgb


@pytest.mark.parametrize("turns", range(4))
@pytest.mark.parametrize("w,h", [(42, 32), (98, 146), (84, 84), (143, 52)])
@pytest.mark.parametrize("ink", [2, 3, 4, 5, 6])
def test_hole(w: int, h: int, ink: int, turns: int) -> None:
    rgb = np.rot90(_cut(w, h, ink), turns)
    if turns % 2:
        w, h = h, w
    old = box(31, 32, w + 32, h + 33)
    rect = holes.inspect(rgb, old)
    assert rect == (32, 32, w + 32, h + 32)
    assert not holes.check_material(rgb, old, rect)


@pytest.mark.parametrize("turns", range(4))
@pytest.mark.parametrize(
    "issue",
    [
        "corner",
        "break",
        "split",
        "nested",
        "color",
        "grey",
        "white_seam",
        "light",
        "thin",
        "nearby",
        "wide",
        "competing",
        "material",
        "unbacked",
    ],
)
def test_cut_veto(turns: int, issue: str) -> None:
    rgb = _cut(96, 96, 2)
    old = box(32, 32, 128, 128)
    if issue == "corner":
        rgb[31, 31] = 255
    elif issue == "break":
        rgb[31, 65] = 255
    elif issue == "split":
        rgb[32:128, 78] = 0
    elif issue == "nested":
        rgb[36:38, 32:128] = 0
    elif issue == "color":
        rgb[62, 77] = (255, 0, 0)
    elif issue == "grey":
        rgb[42:86, 42:86] = 230
    elif issue == "white_seam":
        rgb[:, 70] = 255
    elif issue in ("light", "nearby", "competing"):
        rgb[24:26, 26:134] = 0
        if issue == "light":
            rgb[27, 67] = 255
        elif issue == "nearby":
            rgb[26:30, 32:128] = 255
        else:
            rgb[26:29, 32:128] = 0
    elif issue in ("thin", "wide"):
        rgb = _cut(96, 96, 1 if issue == "thin" else 7)
    elif issue == "material":
        rgb[32, 32] = 232
    elif issue == "unbacked":
        rgb[:30, 32:128] = 255
    rotated = np.rot90(rgb, turns)
    before = rotated.copy()
    if issue in {"material", "unbacked"}:
        rect = holes.inspect(rotated, old)
        with pytest.raises(HoldError, match="material"):
            holes.check_material(rotated, old, rect)
    else:
        with pytest.raises(HoldError):
            holes.inspect(rotated, old)
    assert np.array_equal(before, rotated)


@pytest.mark.parametrize("tone", [79, 80, 205, 243, 249, 250])
@pytest.mark.parametrize("left", [32, 32.5, 33])
def test_new_ink_requires_strict_interior(left: float, tone: int) -> None:
    rgb = _cut(96, 96, 2)
    rgb[24:26, 26:134] = 0
    rgb[62, 32] = tone
    old = box(left, 32, 128, 128)
    rect = holes.inspect(rgb, old)
    if 80 <= tone <= 249:
        with pytest.raises(HoldError, match="material"):
            holes.check_material(rgb, old, rect)
    else:
        assert holes.check_material(rgb, old, rect) == (tone < 80 and left >= 32.5)
