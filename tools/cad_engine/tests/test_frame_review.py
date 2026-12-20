"""Исполняемый контракт и синтетические PDF с независимым поворотом страницы."""

import hashlib
import json
import math
import re
import subprocess
import sys
from copy import deepcopy
from pathlib import Path
from uuid import UUID

import numpy as np
import pymupdf as pdf
import pytest
from shapely import LineString, Polygon, box

from frame_review import cli, edges, holes, review
from frame_review.pixels import RGB, HoldError, mosaic, placements
from frame_review.review import Record, encode, pack, report

JOB = str(UUID(int=5))
REVISION = str(UUID(int=8))


def insert(page: pdf.Page, rgb: RGB, rect: pdf.Rect) -> None:
    h, w = rgb.shape[:2]
    pix = pdf.Pixmap(pdf.csRGB, w, h, rgb.tobytes(), False)
    page.insert_image(rect, pixmap=pix, keep_proportion=False)


def sheet(doc: pdf.Document, issue: str, rotation: int = 0) -> Record:
    page = doc.new_page(width=160, height=120)
    rgb = np.full((480, 640, 3), 228, np.uint8)
    edge = issue in {"foundation", "slab", "edge_overlay", "edge_seam"}
    if edge:
        rgb[:160] = 255
        rgb[160:164] = 0
        rgb[280:325, 320] = 255
        owner = box(10, 41, 150, 110)
        opening = box(80, 70, 80.25, 81.25)
        frame = pdf.Rect(60, 33, 100, 46)
    else:
        owner = box(10, 10, 150, 110)
        opening = box(61, 51, 99, 69)
        frame = pdf.Rect(55, 45, 105, 75)
        rgb[197:283, 237:403] = 0
        rgb[200:280, 240:400] = 255
    if issue in {"ink", "ink_seam"}:
        rgb[200:215, 260] = 0
    elif issue == "material":
        rgb[202, 242] = 231
    elif issue == "white_seam":
        rgb[:, 320] = 255
    if issue.endswith("seam") or issue in {"gap", "overlap"}:
        insert(page, rgb[:, :320], pdf.Rect(0, 0, 80, 120))
        offset = {"gap": 0.001, "overlap": -0.001}.get(issue, 0.0)
        insert(page, rgb[:, 320:], pdf.Rect(80 + offset, 0, 160, 120))
    else:
        insert(page, rgb, page.rect)
    if issue in {"overlay", "edge_overlay"}:
        page.draw_rect(pdf.Rect(75, 35, 85, 55), color=None, fill=(1, 1, 1))
    page.set_rotation(rotation)
    outer, inner = (
        [list(v) for v in owner.exterior.coords],
        [list(v) for v in opening.exterior.coords],
    )
    details = {"roi": 1, "view": "1.1"}
    elements: list[Record] = [
        {
            "id": "p",
            "element_class": "foundation" if issue == "foundation" else "slab",
            "polygons_pt": [[outer, inner]],
            "details": details,
        }
    ]
    if not edge:
        reverse = inner[-2::-1]
        elements.append(
            {
                "id": "h",
                "element_class": "slab_hole",
                "details": details.copy(),
                "polygons_pt": [[[*reverse, reverse[0]]]],
            }
        )
    region = [0.0, 0.0, 1.0, 1.0]
    row: Record = {
        "revision_id": REVISION,
        "page_index": 1,
        "sheet_kind": "foundation" if issue == "foundation" else "horizontal",
        "mask_status": "needs_review",
        "page_size_pt": list(page.rect.br),
        "rotation": rotation,
        "updated_at": "2026-01-02T10:11:12Z",
        "elements": elements,
        "plan_regions_norm": [region],
    }
    bounds = [
        x / d for x, d in zip(frame * page.rotation_matrix, list(page.rect.br) * 2, strict=True)
    ]
    note: Record = {
        "bbox_norm": bounds,
        "snapshot_id": JOB,
        "comment": "Сверить",
        "resolved": False,
        "edge_ids": [],
    }
    frames = [note]
    if issue == "closed":
        note["resolved"] = True
    elif issue == "old":
        note["snapshot_id"] = REVISION
    elif issue == "linked":
        note["edge_ids"] = ["0:0:1:0"]
    elif issue == "wrong_view":
        elements[-1]["details"] = {"roi": 1, "view": "2.1"}
    elif issue == "absent_view":
        row["plan_regions_norm"] = []
    elif issue == "two_views":
        row["plan_regions_norm"] = [region, bounds]
    elif issue == "duplicate":
        frames.append(note.copy())
    elif issue == "duplicate_hole":
        frames.append(dict(note, bbox_norm=[0.3, 0.3, 0.7, 0.7]))
    elif issue == "wrong_ring":
        other = [list(pt) for pt in box(62, 51, 99, 69).exterior.coords]
        elements[-1]["polygons_pt"] = [[other]]
    elif issue == "multipart":
        extra = [list(pt) for pt in box(1, 1, 5, 5).exterior.coords]
        elements[0]["polygons_pt"] = [[outer, inner], [extra]]
    elif issue == "duplicate_id":
        elements.append(elements[-1])
    elif issue in {"stair_review", "shaft_review", "slab_hole", "second_slab"}:
        elements.append(
            dict(elements[-1], id="j", element_class="slab" if issue == "second_slab" else issue)
        )
    return {
        "pdf": "0" * 64,
        "job": JOB,
        "mode": "revit_raster_tiles",
        "page": row,
        "frames": frames,
        "exclude": [bounds] if issue == "excluded" else [],
    }


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
@pytest.mark.parametrize("issue", ["plain", "ink", "seam", "ink_seam", "foundation", "slab"])
def test_comparison_only(issue: str, rotation: int) -> None:
    with pdf.open() as doc:
        data = sheet(doc, issue, rotation)
        before, contents = deepcopy(data), doc[0].read_contents()
        raw = report(doc, data)
        assert raw == report(doc, data) and before == data
        assert contents == doc[0].read_contents() and doc[0].rotation == rotation
        result = json.loads(raw)
    assert not result["holds"]
    (entry,) = result["entries"]
    assert set(entry) == {"proposal", "accepted", "review_only"}
    assert entry["accepted"] is False and entry["review_only"] is True
    q = entry["proposal"]
    assert q["check"] == "geometry-verified" and q["index"] == 0
    assert (q["rotation"], q["page"], q["publication"], q["revision"]) == (
        rotation,
        1,
        JOB,
        REVISION,
    )
    if issue in {"foundation", "slab"}:
        assert q["schema"] == "review.geometry.v1" and q["kind"] == issue
        assert q["original"][1:] == q["variant"][1:]
        assert Polygon(q["variant"][1]).area == 45 / 16
        assert Polygon(q["variant"][0]).bounds == (10, 40, 150, 110)
    else:
        assert q["schema"] == "review.hole.v1" and q["comment"] == "Сверить"
        assert q["owner"]["id"] == "p" and q["owner"]["ring"] == 1
        assert q["risks"] == [risk for risk in ["ink", "seam"] if risk in issue]
        assert Polygon(q["variant"][0]).equals(box(60, 50, 100, 70))


@pytest.mark.parametrize(
    "issue,reason",
    [
        ("closed", "stale"),
        ("old", "stale"),
        ("linked", "edge_ids"),
        ("excluded", "excluded"),
        ("wrong_view", "view"),
        ("two_views", "view"),
        ("absent_view", "view"),
        ("duplicate", "duplicate_frame"),
        ("duplicate_id", "duplicate_mask"),
        ("duplicate_hole", "duplicate_hole"),
        ("wrong_ring", "ring"),
        ("stair_review", "excluded"),
        ("shaft_review", "excluded"),
        ("multipart", "multipart"),
        ("slab_hole", "ambiguous_frame"),
        ("second_slab", "ambiguous_frame"),
        ("material", "material"),
        ("edge_overlay", "visibility"),
        ("overlay", "visibility"),
        ("gap", "seam_gap"),
        ("overlap", "overlap_tile"),
        ("white_seam", "broken_side"),
        ("edge_seam", "ambiguous_tile"),
    ],
)
def test_hold(issue: str, reason: str) -> None:
    with pdf.open() as doc:
        data = sheet(doc, issue)
        result = json.loads(report(doc, data))
    assert not result["entries"]
    count = 2 if issue in {"duplicate", "duplicate_hole"} else 1
    assert result["holds"] == [{"index": i, "reason": reason} for i in range(count)]


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
@pytest.mark.parametrize("old_width,new_width", [(10, 8), (8, 10)])
@pytest.mark.parametrize("side", [-1, 0, 1])
def test_overlap_in_pdf_points(rotation: int, old_width: int, new_width: int, side: int) -> None:
    # В PDF ширины 8 и 10 pt. При 3,5 px/pt локальная координата левого
    # края становится 21.000000000000004, что меняло решение на самом пороге.
    left = 10.04
    right = left + old_width
    if side:
        # Изменяем только старую границу на один шаг float. При сужении
        # пробы больший исходный вырез уменьшает долю, при расширении — наоборот.
        increase = (side > 0) == (new_width > old_width)
        right = math.nextafter(right, math.inf if increase else -math.inf)
    cut = box(left, 40, right, 56)
    expected = box(left, 40, left + new_width, 56)
    with pdf.open() as doc:
        page = doc.new_page(width=120, height=100)
        rgb = np.full((350, 420, 3), 228, np.uint8)
        end = 35 + new_width * 7 // 2
        rgb[137:199, 32 : end + 3] = 0
        rgb[140:196, 35:end] = 255
        insert(page, rgb, page.rect)
        page.set_rotation(rotation)
        tiles = placements(page)
        frame = box(6, 32, 30, 65)
        if side < 0:
            with pytest.raises(HoldError, match=r"^overlap$"):
                holes.propose(page, tiles, cut, frame, [])
        else:
            trial, risks = holes.propose(page, tiles, cut, frame, [])
            assert trial.equals(expected) and not risks


@pytest.mark.parametrize("failed", [True, False])
def test_stair_gate_without_annotation(failed: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    def stairs(*args: object) -> list[Record]:
        if failed:
            raise ValueError("arbitrary_detail")
        return [{"bounds_pt": (70, 55, 71, 56)}]

    monkeypatch.setattr(review, "tile_stairs", stairs)
    with pdf.open() as doc:
        result = json.loads(report(doc, sheet(doc, "plain")))
    reason = "stairs_unverified" if failed else "excluded"
    assert result == {"holds": [{"index": 0, "reason": reason}], "entries": []}


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
def test_one_pixel_empty_at_seam(rotation: int) -> None:
    with pdf.open() as doc:
        page = doc.new_page(width=160, height=120)
        rgb = np.full((480, 640, 3), 222, np.uint8)
        rgb[205:250, 320] = 255
        for i in (0, 1):
            insert(page, rgb[:, i * 320 : (i + 1) * 320], pdf.Rect(i * 80, 0, (i + 1) * 80, 120))
        page.set_rotation(rotation)
        tiles = placements(page)
        patch, rate, _ = mosaic(page, tiles, box(70, 40, 90, 70))
        assert rate == 4 and np.array_equal(patch, rgb[160:280, 280:360])
        assert np.count_nonzero(patch[:, :, 0] == 255) == 45
        with pytest.raises(HoldError, match="overlap_tile"):
            mosaic(page, [*tiles, tiles[1]], box(70, 40, 90, 70))


def test_report_limit() -> None:
    raw = pack(64, {i: {"index": i, "source": "я" * 20000} for i in range(64)}, {})
    assert len(raw) <= 1024**2
    result = json.loads(raw)
    assert result["entries"] and result["holds"]
    indices = [e["proposal"]["index"] for e in result["entries"]]
    assert indices + [h["index"] for h in result["holds"]] == list(range(64))
    assert all(re.fullmatch("[a-z][a-z0-9_]{0,63}", h["reason"]) for h in result["holds"])


def test_mixed_64_frames() -> None:
    with pdf.open() as doc:
        data = sheet(doc, "plain")
        notes = data["frames"]
        assert isinstance(notes, list)
        notes.extend(dict(notes[0], resolved=True, bbox_norm=[0, 0, 0.1, 0.1]) for _ in range(63))
        result = json.loads(report(doc, data))
    assert [e["proposal"]["index"] for e in result["entries"]] == [0]
    assert result["holds"] == [{"index": i, "reason": "stale"} for i in range(1, 64)]


@pytest.mark.parametrize("issue", ["paired", "unknown", "two_axes", "second_path"])
def test_only_isolated_axis_can_explain_white_background(issue: str) -> None:
    with pdf.open() as doc:
        page = doc.new_page(width=100, height=100)
        page.draw_rect(page.rect)
        stream = page.get_contents()[0]
        content = b"q 0.5 0 0 0.5 0 0 cm\n0 g\n0 0 200 100 re f\n1 w\n100 90 m\n100 110 l\nS\n"
        if issue == "second_path":
            content += b"99 100 2 2 re f\n"
        doc.update_stream(stream, content + b"Q\n")
        page = doc.reload_page(page)
        rgb = np.full((400, 400, 3), 255, np.uint8)
        rgb[200:] = 0
        axis = LineString([(50, 0), (50, 100)])
        axes = {"unknown": [], "two_axes": [axis, axis]}.get(issue, [axis])
        track = LineString([(i, 200) for i in range(160, 241)])

        def verify() -> None:
            edges._verify(page, pdf.Matrix(4, 4), track, rgb, box(170, 190, 230, 210), lambda: axes)

        before = page.read_contents()
        if issue == "paired":
            verify()
        else:
            with pytest.raises(HoldError, match="visibility"):
                verify()
        assert page.read_contents() == before


@pytest.mark.parametrize("issue", ["valid", "digest", "rotation", "count", "bad_pdf"])
def test_isolated_cli(tmp_path: Path, issue: str) -> None:
    with pdf.open() as doc:
        data = sheet(doc, "plain", 270)
        raw = doc.tobytes() if issue != "bad_pdf" else b"incorrect"
    data["pdf"] = hashlib.sha256(raw).hexdigest() if issue != "digest" else "0" * 64
    if issue == "rotation":
        row = data["page"]
        assert isinstance(row, dict)
        row["rotation"] = 90
    if issue == "count":
        notes = data["frames"]
        assert isinstance(notes, list)
        data["frames"] = notes * 65
    inputs = {"input.json": encode(data), "input.pdf": raw}
    for name, content in inputs.items():
        (tmp_path / name).write_bytes(content)
    result = subprocess.run(
        [sys.executable, "-I", str(Path(cli.__file__).resolve()), str(tmp_path)],
        cwd=tmp_path,
        check=False,
        capture_output=True,
        timeout=30,
    )
    output = tmp_path / "review.json"
    if issue == "valid":
        assert result.returncode == 0, result.stderr
        first = output.read_bytes()
        assert len(json.loads(first)["entries"]) == 1
        cli.main(tmp_path)
        assert first == output.read_bytes()
    else:
        assert result.returncode and not output.exists()
    assert {f.name: f.read_bytes() for f in tmp_path.iterdir() if f != output} == inputs
