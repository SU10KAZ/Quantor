from kr_thick_recess import recessed_zone, volume_delta
from shapely import box


def test_thickness():
    host = box(0, 0, 5000, 8000)
    zone = box(0, 0, 5000, 4000)
    feet = [box(100, 300, 800, 900)]
    heads = [box(3800, 350, 4100, 800)]
    d = {
        "label_pt": [1, 1, 2, 2],
        "closed_share": 1,
        "top_mm": 0,
        "plate_top_mm": 400,
        "mm": 800,
        "plate_mm": 300,
    }

    def run(z=zone, dd=d, through=(), top=heads):
        return recessed_zone(host, z, dd, 100, 400, feet, top, through)

    assert run().equals(zone)
    assert volume_delta(run(), d) == 10
    assert run(through=[box(0, 3000, 5000, 5000)]).area == 15e6
    assert run(through=[box(1800, 0, 2000, 4500)]) is None
    assert run(through=feet) is None
    assert run(dd=dict(d, closed_share=0.999)) is None
    assert run(top=[]) is None
    assert run(dd=dict(d, plate_mm=400)) is None
    assert run(z=box(-1, 0, 5000, 4000)) is None


def test_preserve_opening():
    host = box(0, 0, 5000, 8000)
    zone = box(0, 0, 5000, 4000)
    hole = box(2200, 2400, 2600, 2700)

    def solve(h):
        d = {
            "label_pt": [1, 1, 2, 2],
            "closed_share": 1,
            "top_mm": 0,
            "plate_top_mm": 400,
            "mm": 800,
            "plate_mm": 300,
        }
        return recessed_zone(
            h,
            zone.difference(hole),
            d,
            100,
            400,
            [box(100, 300, 800, 900)],
            [box(3800, 350, 4100, 800)],
            [],
        )

    assert solve(host) is None
    assert solve(host.difference(hole)).equals(zone.difference(hole))
