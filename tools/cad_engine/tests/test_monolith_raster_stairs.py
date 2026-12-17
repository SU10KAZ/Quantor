import numpy as np
import pytest
from monolith_raster_stairs import stair_zones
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
