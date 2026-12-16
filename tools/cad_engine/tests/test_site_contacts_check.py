"""Локальная проверка использует реальные отверстия и уникальные пары видов."""

from monolith_axis_series import (
    Mark,
    Segment,
    _ray,
    _separate_tracks,
    _series,
    scale_candidate,
)
from monolith_view_masks import composite_marks, slab_title
from site_contacts_check import Alignment, Page, Scene, check, fragment


def test_title_requires_consensus_across_pdf_headings() -> None:
    short = "Схема расположения плит перекрытий на отм."
    full = short + "+12,400"
    assert slab_title(short + "\nВедомость приямков\n" + full) == ("horizontal", full)
    assert slab_title(short) is None
    assert slab_title(full + "\n" + short + "+15,600") is None
    assert slab_title("Ведомость рабочих чертежей\n" + full) is None
    assert slab_title("Схема расположения вертикальных элементов\n" + full) is None
    base = "Схема расположения фундаментных плит (Секция 4)"
    assert slab_title(base) == ("foundation", base)
    assert slab_title(base[:-1]) is None


def test_repeated_annotation_is_not_an_axis_series() -> None:
    assert not composite_marks("А1₁ А1₁ А1₁ Б1₁ Б2₁ Б3₁")
    assert composite_marks("А1₁ А2₁ А3₁ Б1₁ Б2₁ Б3₁")


def test_axis_ray_requires_unique_radial_segment_at_marker_boundary() -> None:
    center = (20.0, 20.0)
    segments = [((30.0, 20.0), (70.0, 20.0))]
    assert _ray(center, 10, segments) == 90
    assert _ray(center, 11, segments) is None
    assert _ray(center, 10, [((30, 20), (30, 50))]) is None
    segments.append(((20, 10), (20, -35)))
    assert _ray(center, 10, segments) is None


def test_composite_scale_requires_matching_independent_chains() -> None:
    x = [Mark(f"А{i}₁", (i * 100, 0), 0) for i in range(1, 4)]
    y = [Mark(f"ПЖ/{i}₁", (0, i * 100), 90) for i in range(1, 4)]
    labels = [((150.0, 15.0), 3500), ((250.0, 15.0), 3500)]
    assert scale_candidate(_series(x + y, labels), [100]) is None
    labels.extend([((15, 150), 3500), ((15, 250), 3500)])
    series = _series(x + y, labels)
    assert scale_candidate(series, [100]) == 35.0
    assert scale_candidate(series, [200]) is None
    assert scale_candidate(_series(x + y + x[:1], labels), []) is None
    assert scale_candidate(_series(x + y, [*labels, ((15, 250), 3700)]), []) is None


def test_coincident_midpoints_need_distinct_vector_spans() -> None:
    primary = [(0.0, 100.0, 3500), (100.0, 200.0, 3500)]
    parallel = [(0.0, 100.0, 2800), (100.0, 200.0, 4200)]
    tracks = {10: primary, 30: parallel}
    lines: list[Segment] = [
        ((0, 15), (100, 15)),
        ((100, 15), (200, 15)),
        ((10, 35), (90, 35)),
        ((90, 35), (210, 35)),
    ]
    assert _separate_tracks(tracks, 0, lines) == primary
    assert parallel[1] in _separate_tracks(tracks, 0, lines[:-1])
    assert parallel[0] in _separate_tracks(tracks, 0, [*lines, ((0, 35), (100, 35))])
    tracks[30] = [(0.0, 100.0, 3200), parallel[1]]
    assert tracks[30][0] in _separate_tracks(tracks, 0, lines)


def test_hole_is_not_support_and_repeated_pairs_are_checked_once() -> None:
    outer = [(0.0, 0.0), (5.0, 0.0), (5.0, 5.0), (0.0, 5.0), (0.0, 0.0)]
    hole = [(1.0, 1.0), (2.0, 1.0), (2.0, 2.0), (1.0, 2.0), (1.0, 1.0)]
    scene: Scene = {
        "accepted": False,
        "views": {"1.1": {"slabs_m": [[outer, hole]], "verticals_m": [[hole]]}},
        "levels": [
            {
                "slab_view": "1.1",
                "vertical_view": "1.1",
                "top_mm": z,
                "thickness_mm": 200,
                "vertical_top_mm": z + 2800 if z < 6000 else None,
            }
            for z in [0, 3000, 6000]
        ],
    }
    result = check(scene)
    assert result["links"] == 2 and result["checked_shapes"] == 1
    assert result["review"] == [
        {
            "lower": "1.1",
            "upper": "1.1",
            "tops_mm": [0, 3000],
            "outside": [{"index": 0, "below_m2": 1.0, "above_m2": 1.0}],
        }
    ]


def test_fragment_checks_different_scales_and_preserves_cutouts() -> None:
    def ring(x: float, y: float, size: float) -> list[tuple[float, float]]:
        return [(x, y), (x + size, y), (x + size, y + size), (x, y + size), (x, y)]

    group: Alignment = {
        "accepted": False,
        "pages": [1, 2, 3],
        "bounds_mm": [(0, 4000), (-4000, 0)],
        "transforms": [
            {"page": n, "offset_mm": (-1000 if n == 2 else 0, 0), "residual_mm": 0}
            for n in (1, 2, 3)
        ],
    }
    pages: dict[int, Page] = {}
    for n, (kind, scale, rings) in enumerate(
        [
            ("foundation", 100, [ring(0, 0, 50)]),
            ("vertical", 50, [ring(40, 20, 20)]),
            ("slab", 100, [ring(0, 0, 40), ring(10, 10, 10)]),
        ],
        1,
    ):
        pages[n] = {
            "page": n,
            "scale": {"mm_per_pt": scale},
            "elements": [
                {"class": kind, "polygons_pt": [rings], "details": {"view": f"{n}.1"}}
            ],
        }
    trial = fragment(group, pages)
    assert trial["intersect_both"] == 0
    assert trial["outside"] == [{"index": 0, "below_m2": 0.0, "above_m2": 1.0}]
