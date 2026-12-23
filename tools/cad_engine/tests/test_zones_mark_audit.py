"""Синтетические тесты аудитора меток помещений (`zones_mark_audit.py`)."""

from __future__ import annotations

import json
import math
from pathlib import Path

import pymupdf
import pytest
from zones_mark_audit import SCHEMA, ZONES_SCHEMA, audit_page, main

W, H = 600.0, 400.0


def _draw_circle(
    page: pymupdf.Page,
    cx: float,
    cy: float,
    r: float,
    *,
    derot: pymupdf.Matrix,
    bezier: bool = False,
) -> None:
    if bezier:
        page.draw_circle(
            pymupdf.Point(cx, cy) * derot,
            r,
            color=(0, 0, 0),
            width=0.8,
        )
        return
    pts = [
        pymupdf.Point(
            cx + r * math.cos(2 * math.pi * i / 16),
            cy + r * math.sin(2 * math.pi * i / 16),
        )
        * derot
        for i in range(16)
    ]
    page.draw_polyline([*pts, pts[0]], color=(0, 0, 0), width=0.8)


def _put_circle_num(
    page: pymupdf.Page,
    cx: float,
    cy: float,
    r: float,
    label: str,
    *,
    derot: pymupdf.Matrix = pymupdf.Identity,
    rotate: int = 0,
    fontsize: float = 10.0,
    bezier: bool = False,
) -> None:
    _draw_circle(page, cx, cy, r, derot=derot, bezier=bezier)
    pos = pymupdf.Point(cx - fontsize * 0.28 * len(label), cy + fontsize * 0.35) * derot
    page.insert_text(
        pos,
        label,
        fontname="helv",
        fontsize=fontsize,
        rotate=rotate,
    )


def _put_text(
    page: pymupdf.Page,
    x: float,
    y: float,
    label: str,
    *,
    derot: pymupdf.Matrix = pymupdf.Identity,
    rotate: int = 0,
) -> None:
    page.insert_text(
        pymupdf.Point(x, y) * derot,
        label,
        fontname="helv",
        fontsize=10,
        rotate=rotate,
    )


def _norm_rect(
    x0: float, y0: float, x1: float, y1: float, page: pymupdf.Page
) -> list[list[float]]:
    w, h = float(page.rect.width), float(page.rect.height)
    return [[x0 / w, y0 / h], [x1 / w, y0 / h], [x1 / w, y1 / h], [x0 / w, y1 / h]]


@pytest.mark.parametrize("rotation", [0, 90])
@pytest.mark.parametrize("bezier", [False, True])
def test_audit_positive_and_negative_cases(rotation: int, bezier: bool) -> None:
    with pymupdf.open() as raw_doc:
        raw_page = raw_doc.new_page(
            width=H if rotation else W, height=W if rotation else H
        )
        raw_page.set_rotation(rotation)
        derot = raw_page.derotation_matrix
        raw_page.set_rotation(0)
        # Положительный: однокомнатная зона с кружком 3 и явной маркой 1.2/3, соседний 4 на границе.
        _put_circle_num(
            raw_page, 80, 80, 9, "3", derot=derot, rotate=rotation, bezier=bezier
        )
        _put_text(raw_page, 50, 50, "1.2/3", derot=derot, rotate=rotation)
        _put_circle_num(
            raw_page, 180, 80, 9, "4", derot=derot, rotate=rotation, bezier=bezier
        )
        # Объединённая зона с 5 и 6.
        _put_circle_num(
            raw_page, 240, 80, 9, "5", derot=derot, rotate=rotation, bezier=bezier
        )
        _put_circle_num(
            raw_page, 300, 80, 9, "6", derot=derot, rotate=rotation, bezier=bezier
        )
        # Захват чужого кружка 8 внутрь 1.2/7.
        _put_circle_num(
            raw_page, 80, 220, 9, "7", derot=derot, rotate=rotation, bezier=bezier
        )
        _put_circle_num(
            raw_page, 130, 220, 9, "8", derot=derot, rotate=rotation, bezier=bezier
        )
        # Дублирующийся номер 9 внутри однокомнатной 1.2/9.
        _put_circle_num(
            raw_page, 240, 220, 9, "9", derot=derot, rotate=rotation, bezier=bezier
        )
        _put_circle_num(
            raw_page, 280, 220, 9, "9", derot=derot, rotate=rotation, bezier=bezier
        )
        # Чужая явная марка внутри 3-1/1 и квартирная марка внутри МОП 3-3.1.
        _put_text(raw_page, 360, 210, "3-1/1", derot=derot, rotate=rotation)
        _put_text(raw_page, 360, 240, "3-2/1", derot=derot, rotate=rotation)
        _put_text(raw_page, 480, 220, "3-1/2", derot=derot, rotate=rotation)
        # Шум: большой осевой кружок (r=30 при шрифте 10) и буквенный кружок A.
        _put_circle_num(
            raw_page,
            80,
            320,
            30,
            "1",
            derot=derot,
            rotate=rotation,
            fontsize=10,
            bezier=bezier,
        )
        _put_circle_num(
            raw_page,
            140,
            320,
            9,
            "A",
            derot=derot,
            rotate=rotation,
            fontsize=10,
            bezier=bezier,
        )
        raw_page.set_rotation(rotation)
        pdf_bytes = raw_doc.tobytes()

    with pymupdf.open("pdf", pdf_bytes) as doc:
        page = doc[0]

        zones_doc = {
            "schema": ZONES_SCHEMA,
            "page_index": 0,
            "zones": [
                {
                    "kind": "room_apartment",
                    "apartment_no": "1.2",
                    "room_mark": "1.2/3",
                    "points": _norm_rect(40, 30, 180, 130, page),
                },
                {
                    "kind": "room_apartment",
                    "apartment_no": "1.2",
                    "room_mark": "1.2/5+1.2/6",
                    "points": _norm_rect(200, 30, 340, 130, page),
                },
                {
                    "kind": "room_apartment",
                    "apartment_no": "1.2",
                    "room_mark": "1.2/7",
                    "points": _norm_rect(40, 170, 180, 270, page),
                },
                {
                    "kind": "room_apartment",
                    "apartment_no": "1.2",
                    "room_mark": "1.2/9",
                    "points": _norm_rect(200, 170, 320, 270, page),
                },
                {
                    "kind": "room_apartment",
                    "apartment_no": "3-1",
                    "room_mark": "3-1/1",
                    "points": _norm_rect(340, 170, 440, 270, page),
                },
                {
                    "kind": "room_mop",
                    "apartment_no": None,
                    "room_mark": "3-3.1",
                    "points": _norm_rect(450, 170, 560, 270, page),
                },
                {
                    "kind": "room_apartment",
                    "apartment_no": "1.2",
                    "room_mark": "1.2/2",
                    "points": _norm_rect(40, 285, 180, 355, page),
                },
            ],
        }
        report = audit_page(page, zones_doc)
        assert report["schema"] == SCHEMA
        assert report["circles_found"] == 8
        assert report["explicit_marks_found"] == 4
        assert report["extra_marks_by_index"] == {
            "2": ["8"],
            "3": ["9 (×2)"],
            "4": ["3-2/1"],
            "5": ["3-1/2"],
        }


def test_cli_roundtrip(tmp_path: Path) -> None:
    pdf_path = tmp_path / "plan.pdf"
    zones_path = tmp_path / "zones.json"
    out_path = tmp_path / "audit.json"
    with pymupdf.open() as doc:
        page = doc.new_page(width=400, height=300)
        _put_circle_num(page, 100, 100, 9, "2")
        _put_circle_num(page, 150, 100, 9, "3")
        doc.save(pdf_path)
        zones_doc = {
            "schema": ZONES_SCHEMA,
            "page_index": 0,
            "zones": [
                {
                    "kind": "room_apartment",
                    "apartment_no": "1",
                    "room_mark": "1/2",
                    "points": _norm_rect(50, 50, 200, 160, page),
                }
            ],
        }
    zones_path.write_text(json.dumps(zones_doc), encoding="utf-8")
    code = main(
        [
            "--pdf",
            str(pdf_path),
            "--page-index",
            "0",
            "--zones",
            str(zones_path),
            "--out",
            str(out_path),
        ]
    )
    assert code == 0
    payload = json.loads(out_path.read_text(encoding="utf-8"))
    assert payload["extra_marks_by_index"] == {"0": ["3"]}


def test_audit_handles_filled_vertical_marks_null_room_mark_and_nan_polygon() -> None:
    with pymupdf.open() as doc:
        page = doc.new_page(width=400, height=300)
        # Залитый + обведённый кружок ("fs") и вертикально ориентированный номер комнаты.
        page.draw_circle(
            pymupdf.Point(80, 80), 9, color=(0, 0, 0), fill=(1, 1, 1), width=0.8
        )
        page.insert_text(pymupdf.Point(77.2, 83.5), "2", fontname="helv", fontsize=10)
        page.draw_circle(
            pymupdf.Point(130, 80), 9, color=(0, 0, 0), fill=(1, 1, 1), width=0.8
        )
        page.insert_text(
            pymupdf.Point(133.5, 82.8), "4", fontname="helv", fontsize=10, rotate=90
        )
        # Марки при room_mark=None: своя 1.2/1 допускается, чужая 3-2/1 ловится.
        _put_text(page, 210, 80, "1.2/1")
        _put_text(page, 210, 120, "3-2/1")

        zones_doc = {
            "schema": ZONES_SCHEMA,
            "page_index": 0,
            "zones": [
                {
                    "kind": "room_apartment",
                    "apartment_no": "1.2",
                    "room_mark": "1.2/2",
                    "points": _norm_rect(40, 40, 170, 130, page),
                },
                {
                    "kind": "room_apartment",
                    "apartment_no": "1.2",
                    "room_mark": None,
                    "points": _norm_rect(190, 40, 320, 160, page),
                },
                {
                    "kind": "room_apartment",
                    "apartment_no": "1.2",
                    "room_mark": "1.2/9",
                    "points": [[float("nan"), 0.1], [0.5, 0.1], [0.5, 0.5]],
                },
            ],
        }
        report = audit_page(page, zones_doc)
        assert report["circles_found"] == 2
        assert report["extra_marks_by_index"] == {
            "0": ["4"],
            "1": ["3-2/1"],
        }
