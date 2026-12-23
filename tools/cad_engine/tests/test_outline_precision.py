"""Контракт передачи до округления, синтетические отрицательные контроли."""

import json
import math

import pytest
from outline_precision import Frame, Source, dependency_holds, transfer
from shapely import GeometryCollection, MultiPolygon, Polygon, box
from shapely.geometry.base import BaseGeometry

FRAME = Frame(120.5, 230.125, 35.28)
SHELL = box(0, 0, 10, 10)
HOLE = box(1, 1, 4, 4)
PLATE = Polygon(SHELL.exterior, [HOLE.exterior])
NOTCH = Polygon([(0, 0), (10, 0), (10, 10), (6, 10), (6, 4), (5.99996, 4), (5.99996, 10), (0, 10)])


@pytest.mark.parametrize("rotation", [0, 90])
@pytest.mark.parametrize("sx", [-1, 1])
@pytest.mark.parametrize("sy", [-1, 1])
def test_full_precision(rotation: int, sx: int, sy: int) -> None:
    frame = Frame(1.25, 3.75, 35.28, rotation, sx, sy)
    geom = MultiPolygon([PLATE, box(10.00004, 0, 12, 12)])
    source = Source(geom, frame)
    result = transfer(source)
    assert result.payload and not result.reasons
    assert transfer(source, received=result.payload) == result
    decoded = json.loads(result.payload)
    for key, scale in (("polygons_pt", 1.0), ("polygons_mm", frame.k)):
        a, b = [Polygon(p[0], p[1:]) for p in decoded[key]]
        assert len(a.interiors) == 1 and not b.interiors
        assert a.area == pytest.approx(91 * scale**2)
        assert a.distance(b) == pytest.approx(0.00004 * scale)
    x, y = decoded["polygons_mm"][0][0][0]
    u, v = (0, 10) if rotation else (10, 0)
    assert (x, y) == pytest.approx(((u - 1.25) * sx * frame.k, (v - 3.75) * sy * frame.k))


def test_notch_stays_on_boundary() -> None:
    result = transfer(Source(NOTCH, FRAME))
    assert result.payload
    data = json.loads(result.payload)
    for key, digits in (("polygons_pt", 3), ("polygons_mm", 1)):
        (part,) = data[key]
        (shell,) = part
        assert Polygon(shell).is_valid
        assert not Polygon([(round(x, digits), round(y, digits)) for x, y in shell]).is_valid
    cut = Source(HOLE, FRAME, "notch")
    payload = transfer(cut).payload
    assert payload and json.loads(payload)["cut"] == "notch"
    assert transfer(Source(HOLE, FRAME, "hole"), received=payload).payload is None


@pytest.mark.parametrize(
    "geom",
    [
        Polygon(),
        Polygon([(0, 0), (4, 4), (0, 4), (4, 0)]),
        Polygon([(0, 0, 1), (10, 0, 1), (10, 10, 1)]),
        GeometryCollection([SHELL, HOLE.exterior]),
        MultiPolygon([SHELL, HOLE]),
        MultiPolygon([SHELL, box(10, 10, 12, 12)]),
        MultiPolygon([SHELL, box(10 + 1e-12, 1, 12, 5)]),
        Polygon(SHELL.exterior, [[(0, 5), (1, 6), (1, 4)]]),
        Polygon(SHELL.exterior, [box(1e-12, 2, 4, 5).exterior]),
        Polygon(SHELL.exterior, [HOLE.exterior, box(4 + 1e-12, 2, 6, 4).exterior]),
    ],
)
def test_stop_preserves_source(geom: BaseGeometry) -> None:
    before = geom.wkb
    source = Source(geom, FRAME)
    result = transfer(source)
    assert result.reasons and result.payload is None
    assert result.source is source and source.geom.wkb == before


@pytest.mark.parametrize(
    "frame",
    [None, Frame(0, 0, 0), Frame(0, 0, math.nan), Frame(0, 0, 1, 45), Frame(0, 0, 1, sx=2)],
)
def test_bad_frame(frame: Frame | None) -> None:
    assert transfer(Source(PLATE, frame)).reasons == ("frame",)


def test_cancellation_in_mm() -> None:
    result = transfer(Source(PLATE, Frame(1e18, 0, 1)))
    assert result.payload is None and "mm:invalid" in result.reasons
    assert "inverse:vertex" in result.reasons


@pytest.mark.parametrize("key", ["polygons_pt", "polygons_mm"])
def test_damage_to_one_projection(key: str) -> None:
    source = Source(PLATE, FRAME)
    payload = transfer(source).payload
    assert payload
    data = json.loads(payload)
    for point in data[key][0][1]:
        point[0] += 0.1  # площадь и количество вырезов не меняются
    assert transfer(source, received=json.dumps(data)).reasons == ("wire_changed",)
    data[key][0].pop()
    assert transfer(source, received=json.dumps(data)).payload is None
    data[key].clear()
    assert transfer(source, received=json.dumps(data)).payload is None
    assert transfer(source, received=payload[:-1]).payload is None
    duplicate = '{"cut":"notch",' + payload[1:]
    assert transfer(source, received=duplicate).reasons == ("duplicate_key",)


@pytest.mark.parametrize("value", [None, "", " ", 0, False, [], {}, b"{}"])
def test_missing_wire(value: object) -> None:
    assert transfer(Source(PLATE, FRAME), received=value).reasons == ("missing_wire",)


@pytest.mark.parametrize(
    "patch",
    [
        '{"k":true}',
        '{"k":null}',
        '{"k":"3"}',
        '{"sx":true}',
        '{"rotation_deg":false}',
        '{"x0":false}',
        '{"sy":null}',
        '{"y0":"0"}',
    ],
)
def test_untyped_frame(patch: str) -> None:
    frame = Frame(**{"k": 3, "x0": 0, "y0": 0, **json.loads(patch)})
    assert transfer(Source(PLATE, frame)).reasons == ("frame",)


def test_dependency_is_not_view_permission() -> None:
    a = transfer(Source(SHELL, FRAME))
    for x in (10 - 1e-12, 10 + 1e-12):
        b = transfer(Source(box(x, 1, 15, 5), FRAME))
        assert dependency_holds(a, b)
        assert a.payload and b.payload
    assert not dependency_holds(a, transfer(Source(box(10, 1, 15, 5), FRAME)))
    assert not dependency_holds(a, transfer(Source(HOLE, FRAME)))
    assert dependency_holds(a, transfer(Source(HOLE, Frame(0, 0, 3))))


def test_changed_touch_blocks_dependency_only() -> None:
    frame = Frame(1000, 2000, 1)
    a = transfer(Source(SHELL, frame))
    b = transfer(Source(box(math.nextafter(10, math.inf), 1, 15, 5), frame))
    assert a.payload and b.payload
    assert dependency_holds(a, b) == ("relation_changed",)
