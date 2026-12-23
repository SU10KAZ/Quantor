from collections.abc import Callable
from dataclasses import replace

import cad_monolith.plan_masks
import monolith_raster_stairs
import numpy as np
import pymupdf
import pytest
from cad_monolith.params import load_params
from cad_monolith.plan_masks import Layers
from monolith_raster_stairs import stair_zones
from monolith_view_masks import process
from outline_control import fixture
from PIL import Image, ImageDraw


@pytest.mark.parametrize("turns", range(4))
@pytest.mark.parametrize("flip", [False, True])
@pytest.mark.parametrize("case", ["break", "hatch", "cross", "irregular", "sign_only"])
def test_stair_break_and_regular_treads(turns: int, flip: bool, case: str) -> None:
    image = Image.new("L", (240, 240), 230)
    pen = ImageDraw.Draw(image)
    if case != "sign_only":
        for i in range(8):
            y = 40 + i * 16 + (6 if i % 2 and case == "irregular" else 0)
            pen.line((70, y, 140, y), fill=25)
    if case != "hatch":
        pen.line((70, 174, 96, 174), fill=25)
        pen.line((114, 174, 140, 174), fill=25)
        pen.line((105, 158, 105, 190), fill=25)
        if case != "cross":
            pen.line((96, 174, 105, 158), fill=25)
            pen.line((105, 190, 114, 174), fill=25)
    g = np.asarray(image)
    zones = stair_zones(np.rot90(g[::-1] if flip else g, turns))
    if case == "break":
        assert len(zones) == 1
        x, y, u, v = zones[0]
        assert sorted((u - x, v - y)) == [71, 135]
    else:
        assert not zones


@pytest.mark.parametrize("source", ["tiles", "mixed", "vector", "single_raster"])
@pytest.mark.parametrize("budget", [False, True])
def test_view_masks_keeps_zones_only_for_tile_sources(
    monkeypatch: pytest.MonkeyPatch, source: str, budget: bool
) -> None:
    raw, view, _ = fixture(100, "vector", 450)
    original: Callable[..., Layers] = cad_monolith.plan_masks.extract
    zone: dict[str, object] = {"roi": 1, "bounds_pt": (320.0, 320.0, 380.0, 380.0)}

    def extract(*args: object, **kwargs: object) -> Layers:
        return replace(original(*args, **kwargs), source=source)

    def stairs(*args: object, **kwargs: object) -> list[dict[str, object]]:
        if budget:
            raise ValueError("stair_stroke_budget")
        return [zone]

    monkeypatch.setattr(cad_monolith.plan_masks, "extract", extract)
    monkeypatch.setattr(monolith_raster_stairs, "tile_stairs", stairs)
    with pymupdf.open(stream=raw, filetype="pdf") as doc:
        result, _, _ = process(
            doc, doc[0], load_params(None), [view], [], "horizontal", empty_sheet=False
        )
    diagnostics = result["diagnostics"]
    assert isinstance(diagnostics, dict) and result["elements"]
    searched = source in ("tiles", "mixed")
    assert diagnostics.get("raster_stairs") == (
        [zone] if searched and not budget else None
    )
    assert diagnostics.get("raster_stair_holds") == (
        [1] if searched and budget else None
    )
