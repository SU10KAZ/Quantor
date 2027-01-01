"""Синтетические CAD-PDF и IFC4. Чтение файлов через реальные библиотеки."""

import re
from collections.abc import Callable
from dataclasses import replace
from hashlib import sha256
from itertools import pairwise
from math import cos, sin, tau
from pathlib import Path
from random import Random
from struct import unpack

import pymupdf as fitz
import pytest
from ifcopenshell import validate

from tools.ifc_core._rv12_entities import RV12_ENTITIES
from tools.ifc_core.candidates import (
    find_elevation_candidates,
    nearest_label,
    parse_elevation_mm,
    parse_slab_mark,
    parse_slab_thickness_mm,
)
from tools.ifc_core.contracts import (
    EvidenceRef,
    ExtractedSheet,
    Polygon2D,
    Segment2D,
    VerificationReport,
)
from tools.ifc_core.extract import (
    Ring,
    extract_pdf_page,
    reconstruct_polygons,
    render_crop_png,
)
from tools.ifc_core.ifc_io import (
    SlabSpec,
    _compare,
    _mesh_metrics,
    verify_ifc,
    write_slabs_ifc,
)
from tools.ifc_core.moscow_profile import check_moscow_ifc


def _area(ring: Ring) -> float:
    return sum(x * v - y * u for (x, y), (u, v) in pairwise((*ring, ring[0]))) / 2


def _rectangle(count: int, offset: float, size: float, prefix: str) -> list[Segment2D]:
    low, mid, high = offset, offset + size / 2, offset + size
    points = [(low, low), (mid, low), (high, low), (high, high), (low, high)]
    if count == 8:
        points.insert(3, (high, mid))
        points.insert(5, (mid, high))
        points.append((low, mid))
    result: list[Segment2D] = []
    for i, (a, b) in enumerate(pairwise([*points, points[0]])):
        x, y = a
        u, v = b
        # Зазор 0,05 pt у каждого стыка, в том числе на углах.
        x += 0.05 * ((u > x) - (u < x))
        y += 0.05 * ((v > y) - (v < y))
        coords = (x, y, u, v) if i % 2 else (u, v, x, y)
        result.append(Segment2D(*coords, f"{prefix}{i}"))
    return result


@pytest.mark.parametrize(("outside", "inside"), [(5, 8), (8, 5)])
def test_broken_rectangle_and_hole(outside: int, inside: int) -> None:
    lines = _rectangle(outside, 0, 100, "a") + _rectangle(inside, 20, 30, "b")
    expected = {line.evidence_id for line in lines}
    lines.extend([Segment2D(0, 0, 10, 10, "tail"), Segment2D(1, 1, 1, 1, "zero")])
    Random(42).shuffle(lines)
    (polygon,) = reconstruct_polygons(lines)
    (hole,) = polygon.holes
    assert len(polygon.outer) == len(hole) == 4
    assert _area(polygon.outer) == pytest.approx(10000)
    assert _area(hole) == pytest.approx(-900)
    assert set(polygon.evidence_ids) == expected
    assert reconstruct_polygons(lines, tol_pt=0.01) == ()
    assert reconstruct_polygons(lines[::-1]) == (polygon,)


def test_open_path_and_crossed_ring() -> None:
    assert reconstruct_polygons(_rectangle(5, 0, 100, "a")[:-1]) == ()
    points = [(0, 0), (7, 5), (0, 5), (3, 0), (0, 0)]
    assert (
        reconstruct_polygons([Segment2D(*p, *q, "x") for p, q in pairwise(points)])
        == ()
    )


def test_many_short_chords() -> None:
    points = [(10 * cos(tau * i / 50), 10 * sin(tau * i / 50)) for i in range(50)]
    lines = [Segment2D(*points[i - 1], *p, str(i)) for i, p in enumerate(points)]
    (polygon,) = reconstruct_polygons(lines)
    assert len(polygon.outer) == len(polygon.evidence_ids) == 50
    assert _area(polygon.outer) == pytest.approx(_area(tuple(points)))


def test_concave_outline_and_nested_island() -> None:
    points = [(0, 0), (100, 0), (100, 50), (50, 50), (50, 100), (0, 100), (0, 0)]
    lines = [Segment2D(*p, *q, "outline") for p, q in pairwise(points)]
    lines += _rectangle(5, 10, 30, "hole") + _rectangle(5, 20, 10, "island")
    lines += _rectangle(5, 60, 10, "outside")
    outer, island, outside = reconstruct_polygons(lines)
    assert len(outer.holes) == 1
    assert island.holes == outside.holes == ()
    assert set(outer.evidence_ids) == {"outline", *(f"hole{i}" for i in range(5))}


@pytest.mark.parametrize(
    ("text", "value"),
    [
        ("+3,600", 3600),
        ("+3.600", 3600),
        ("-0,450", -450),
        ("±0,000", 0),
        ("0.000", 0),
        ("отм. −2,100", -2100),
        ("3,60", None),
        ("1.2345", None),
    ],
)
def test_elevation(text: str, value: int | None) -> None:
    assert parse_elevation_mm(text) == value


@pytest.mark.parametrize("text", ["Пм-1", "ПМ1", "П1", "П-2"])
def test_mark(text: str) -> None:
    assert parse_slab_mark(f"Плита {text} (план)") == text
    assert parse_slab_mark("АП-12") is None


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Пм-1 h=200", 200),
        ("h = 220 мм", 220),
        ("t=180", 180),
        ("толщ. 200", 200),
        ("H=150мм", 150),
        ("h=0", None),
        ("t=-150", None),
        ("h=0.200", None),
        ("height=250", None),
        ("П-200", None),
    ],
)
def test_slab_thickness(text: str, expected: int | None) -> None:
    assert parse_slab_thickness_mm(text) == expected


def test_multiple_levels_in_one_span() -> None:
    span = EvidenceRef(
        "a", "doc", "rev", 1, (1, 2, 3, 4), "text", "отм.+3,600 / +3,400"
    )
    levels = find_elevation_candidates([span])
    assert [(c.elevation_mm, c.evidence_ids) for c in levels] == [
        (3400, ("a",)),
        (3600, ("a",)),
    ]


def test_nearest_mark_and_evidence() -> None:
    source = EvidenceRef("a", "doc", "rev", 1, (40, 20, 60, 30), "text", "+3,600")
    items = [
        source,
        replace(source, id="b", source_text="+3.600"),
        replace(source, id="other", page=2, source_text="П-1"),
        replace(source, id="far", bbox_pt=(5, 20, 25, 30), source_text="П-2"),
        replace(source, id="near", bbox_pt=(40, 32, 60, 42), source_text="П-3"),
    ]
    (level,) = find_elevation_candidates(items)
    assert (level.elevation_mm, level.mark, level.evidence_ids) == (
        3600,
        "П-3",
        ("a", "b", "near"),
    )
    assert find_elevation_candidates(items, ["П-2"])[0].mark == "П-2"
    assert find_elevation_candidates(items, ["П-1"])[0].mark is None
    label = (items[-1], "П-3")
    assert nearest_label((50, 25), [label], max_distance_pt=12) == label
    assert nearest_label((50, 25), [label], max_distance_pt=11) is None


def test_pdf_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "drawing.pdf"
    new_pdf: Callable[[], fitz.Document] = fitz.open
    font: Callable[[str], fitz.Font] = fitz.Font
    quad: Callable[..., fitz.Quad] = fitz.Quad
    with new_pdf() as doc:
        page: fitz.Page = doc.new_page(width=400, height=300)
        page.draw_rect((20, 60, 350, 250))
        page.draw_quad(quad((60, 90), (100, 90), (60, 130), (100, 130)))
        page.draw_line((10, 270), (160, 270))
        page.draw_line((380, 60), (380, 250))
        insert_font: Callable[[str, None, bytes], int] = page.insert_font
        insert_font("Label", None, font("helv").buffer)
        page.insert_text((30, 30), "План плиты Пм-1", fontname="Label")
        page.insert_text((120, 100), "+3,600")
        page.insert_text((120, 130), "+3,400")
        rotate: Callable[[int], None] = page.set_rotation
        rotate(90)
        doc.save(path)
    result = extract_pdf_page(path, revision_id="second")
    assert isinstance(result, ExtractedSheet)
    assert result.document_sha256 == sha256(path.read_bytes()).hexdigest()
    assert (result.width_pt, result.height_pt) == (400, 300)
    assert result.page == 1
    assert all(e.revision_id == "second" and e.page == 1 for e in result.evidences)
    assert len(result.segments) == 10
    assert all(isinstance(s, Segment2D) for s in result.segments)
    (slab,) = result.polygons
    assert isinstance(slab, Polygon2D)
    (hole,) = slab.holes
    assert _area(slab.outer) + _area(hole) == pytest.approx(330 * 190 - 40 * 40)
    by_kind = {e.kind: e for e in result.evidences}
    assert by_kind["quad"].bbox_pt == (60, 90, 100, 130)
    horizontal, vertical = (e for e in result.evidences if e.kind == "line")
    assert horizontal.bbox_pt == pytest.approx((10, 269.999, 160, 270.001))
    assert vertical.bbox_pt == pytest.approx((379.999, 60, 380.001, 250))
    assert result.segments[-2:] == (
        Segment2D(10, 270, 160, 270, horizontal.id),
        Segment2D(380, 60, 380, 250, vertical.id),
    )
    assert set(slab.evidence_ids) == {by_kind["rect"].id, by_kind["quad"].id}
    levels = find_elevation_candidates(result.evidences)
    assert [(c.elevation_mm, c.mark) for c in levels] == [
        (3400, "Пм-1"),
        (3600, "Пм-1"),
    ]
    assert all(len(c.evidence_ids) == 2 for c in levels)
    png = render_crop_png(path, 0, by_kind["rect"].bbox_pt, dpi=72)
    assert png.startswith(b"\x89PNG\r\n\x1a\n")
    assert unpack(">II", png[16:24]) == (190, 330)


SLAB = SlabSpec(
    element_key="slab-1",
    global_id="1PYAAAAAAAAAAAAAAAAAAA",
    mark="Пм-1",
    outer_mm=((0, 0), (5000, 0), (5000, 4000), (0, 4000)),
    holes_mm=(((1000, 1000), (1000, 2000), (2000, 2000), (2000, 1000)),),
    bottom_mm=3400,
    top_mm=3600,
    storey="Этаж 2",
)


def test_ifc_round_trip(tmp_path: Path) -> None:
    path = tmp_path / "slabs.ifc"
    digest = write_slabs_ifc([SLAB], path)
    assert digest == sha256(path.read_bytes()).hexdigest()
    step = path.read_text(encoding="ascii")
    assert "FILE_DESCRIPTION(('ViewDefinition [ReferenceView_V1.2]'),'2;1');" in step
    entities = set(re.findall(r"^#\d+=(\w+)\(", step, re.MULTILINE))
    assert (
        {"IFCCARTESIANPOINTLIST2D", "IFCINDEXEDPOLYCURVE"} <= entities <= RV12_ENTITIES
    )
    assert step.count("IFCLINEINDEX((1,2,3,4,1))") == 2
    make_logger: Callable[[], validate.json_logger] = validate.json_logger
    logger = make_logger()
    validate.validate(str(path), logger, express_rules=True)
    assert logger.statements == []
    result = verify_ifc(path, [SLAB])
    assert isinstance(result, VerificationReport)
    assert result.ok, result.issues
    assert result.ifc_sha256 == digest and result.checked_elements == 1
    assert result.measured_volumes_m3[SLAB.global_id] == pytest.approx(
        (5000 * 4000 - 1000 * 1000) * 200 / 1e9
    )


def test_coordination_view(tmp_path: Path) -> None:
    path = tmp_path / "coordination.ifc"
    write_slabs_ifc([SLAB], path, view_definition="CoordinationView")
    step = path.read_text(encoding="ascii")
    assert "ViewDefinition [CoordinationView]" in step
    assert "IFCPOLYLINE(" in step
    assert verify_ifc(path, [SLAB]).ok


def test_multi_solid_slab_with_two_openings(tmp_path: Path) -> None:
    path = tmp_path / "multi.ifc"
    outer = tuple((x - 6000, y + 500) for x, y in SLAB.outer_mm)
    hole = tuple((x - 6000, y + 500) for x, y in SLAB.holes_mm[0])
    slab = replace(SLAB, extra_profiles_mm=((outer, (hole,)),))
    digest = write_slabs_ifc([slab], path, view_definition="ReferenceView_V1.2")
    step = path.read_text(encoding="ascii")
    assert step.count("IFCSLAB(") == 1
    assert step.count("IFCINDEXEDPOLYCURVE(") == 4
    assert step.count("IFCRELVOIDSELEMENT(") == 2
    assert re.search(r"'Body','SweptSolid',\(#\d+,#\d+\)", step)
    report = verify_ifc(path, [slab], expected_sha256=digest)
    assert report.ok, report.issues
    assert report.measured_volumes_m3 == {slab.global_id: pytest.approx(7.6)}
    profile = check_moscow_ifc(path, expected_sha256=digest)
    assert profile.content_verified, profile.schema_issues
    assert profile.disallowed_entities == ()

    moved = tuple((x + 100, y) for x, y in hole)
    wrong = replace(slab, extra_profiles_mm=((outer, (moved,)),))
    report = verify_ifc(path, [wrong])
    assert not report.ok and any("профиль" in issue for issue in report.issues)


def test_unexpected_disconnected_solid(tmp_path: Path) -> None:
    path = tmp_path / "unexpected.ifc"
    extra = ((5100, 0), (5200, 0), (5200, 100), (5100, 100))
    write_slabs_ifc([replace(SLAB, extra_profiles_mm=((extra, ()),))], path)
    report = verify_ifc(path, [SLAB])
    assert not report.ok
    assert any("компонент связности 2" in issue for issue in report.issues)


def test_mesh_balances_shared_edge_and_rejects_broken_faces() -> None:
    # Треугольные призмы касаются ребром 0–3. В каждом направлении по две грани.
    outer = ((0, 0), (1000, 0), (0, 1000))
    other = ((0, 0), (-1000, 0), (0, -1000))
    slab = replace(
        SLAB,
        outer_mm=outer,
        holes_mm=(),
        bottom_mm=0,
        top_mm=1000,
        extra_profiles_mm=((other, ()),),
    )
    points = [
        (x / 1000, y / 1000, z)
        for ring in (outer, other[1:])
        for z in (0, 1)
        for x, y in ring
    ]
    vertices = tuple(coord for point in points for coord in point)
    first = (0, 4, 3, 0, 1, 4, 1, 2, 5, 1, 5, 4, 2, 0, 3, 2, 3, 5, 0, 2, 1, 3, 4, 5)
    second = tuple((0, 6, 7, 3, 8, 9)[i] for i in first)
    faces = first + second
    mesh = _mesh_metrics(vertices, faces)
    assert mesh.has_pinched_edges and mesh.components == 1
    assert mesh.holes is None
    assert mesh.volume_m3 == pytest.approx(1)
    assert mesh.bbox_mm == (-1000, -1000, 0, 1000, 1000, 1000)
    assert _compare(slab, mesh, 0.5, 0.005) == []
    moved = ((0, 0), (-1000, 0), (-1000, -1000))
    wrong = replace(slab, extra_profiles_mm=((moved, ()),))
    assert any("профиль" in issue for issue in _compare(wrong, mesh, 0.5, 0.005))
    for broken in (faces[3:], (0, 3, 4, *faces[3:])):
        with pytest.raises(ValueError, match="^Незамкнутая сетка$"):
            _mesh_metrics(vertices, broken)
    with pytest.raises(ValueError, match="Неиспользуемые вершины"):
        _mesh_metrics(vertices, first)


def test_reference_view_rejects_disallowed_entity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        "tools.ifc_core.ifc_io.RV12_ENTITIES", RV12_ENTITIES - {"IFCSLAB"}
    )
    with pytest.raises(ValueError, match="IFCSLAB"):
        write_slabs_ifc([SLAB], tmp_path / "bad.ifc")


def test_missing_opening(tmp_path: Path) -> None:
    path = tmp_path / "solid.ifc"
    write_slabs_ifc([replace(SLAB, holes_mm=())], path)
    result = verify_ifc(path, [SLAB])
    assert not result.ok and any("объём" in issue for issue in result.issues)
    assert any("объявлено отверстий 0, ожидалось 1" in s for s in result.issues)
    assert result.measured_volumes_m3[SLAB.global_id] == pytest.approx(4.0)


def test_extra_declared_opening_even_if_mesh_is_unchanged(tmp_path: Path) -> None:
    path = tmp_path / "extra.ifc"
    outside = tuple((x + 5000, y) for x, y in SLAB.holes_mm[0])
    write_slabs_ifc([replace(SLAB, holes_mm=(outside,))], path)
    report = verify_ifc(path, [replace(SLAB, holes_mm=())])
    assert report.measured_volumes_m3[SLAB.global_id] == pytest.approx(4.0)
    assert not report.ok
    assert any("объявлено отверстий 1, ожидалось 0" in s for s in report.issues)


def test_opening_outside_slab_below_volume_tolerance(tmp_path: Path) -> None:
    path = tmp_path / "tiny.ifc"
    expected = replace(SLAB, holes_mm=(((50, 50), (60, 50), (60, 60), (50, 60)),))
    moved = tuple((x + 5000, y) for x, y in expected.holes_mm[0])
    write_slabs_ifc([replace(expected, holes_mm=(moved,))], path)
    result = verify_ifc(path, [expected])
    assert not result.ok and any("сквозных" in issue for issue in result.issues)


def test_same_volume_with_displaced_opening(tmp_path: Path) -> None:
    path = tmp_path / "moved.ifc"
    moved = tuple((x + 100, y + 100) for x, y in SLAB.holes_mm[0])
    write_slabs_ifc([replace(SLAB, holes_mm=(moved,))], path)
    result = verify_ifc(path, [SLAB])
    assert result.measured_volumes_m3[SLAB.global_id] == pytest.approx(3.8)
    assert not result.ok and any("профиль" in issue for issue in result.issues)


def test_world_z_shift(tmp_path: Path) -> None:
    path = tmp_path / "shift.ifc"
    write_slabs_ifc([replace(SLAB, bottom_mm=3405, top_mm=3605)], path)
    result = verify_ifc(path, [SLAB])
    assert not result.ok and any("bbox" in issue for issue in result.issues)
    assert result.measured_volumes_m3[SLAB.global_id] == pytest.approx(3.8)


def test_storeys_and_element_set(tmp_path: Path) -> None:
    path = tmp_path / "storeys.ifc"
    other = replace(
        SLAB,
        global_id="2PYAAAAAAAAAAAAAAAAAAA",
        element_key="slab-2",
        storey="Этаж 3",
        bottom_mm=7000,
        top_mm=7200,
        holes_mm=SLAB.holes_mm
        + (((3000, 1000), (3400, 1000), (3400, 1400), (3000, 1400)),),
    )
    write_slabs_ifc([SLAB, other], path)
    result = verify_ifc(path, [other, SLAB])
    assert result.ok and result.checked_elements == 2, result.issues
    assert not verify_ifc(path, [SLAB]).ok
    write_slabs_ifc([SLAB], path)
    result = verify_ifc(path, [other, SLAB])
    assert not result.ok and any(other.global_id in issue for issue in result.issues)


def test_damaged_ifc(tmp_path: Path) -> None:
    path = tmp_path / "truncated.ifc"
    write_slabs_ifc([SLAB], path)
    path.write_bytes(path.read_bytes()[:-12])
    result = verify_ifc(path, [SLAB])
    assert not result.ok and result.issues and result.checked_elements == 0
