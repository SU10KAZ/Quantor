"""Аудитор меток помещений на плане PDF: выявление захваченных чужих номеров комнат в автозонах.

Запускается интерпретатором CAD (`CAD_ENGINE_PYTHON`):
    python -I -B zones_mark_audit.py --pdf <in.pdf> --page-index <0> --zones <z.json> --out <out.json>
"""

from __future__ import annotations

import argparse
import json
import math
import re
from collections import Counter
from pathlib import Path
from typing import Final

import pymupdf
from shapely.errors import GEOSException
from shapely.geometry import Point, Polygon

SCHEMA: Final = "quantor.cad_zones.mark_audit.v1"
ZONES_SCHEMA: Final = "quantor.cad_mep.zones.v1"

_CIRCLE_DIGIT_RE: Final = re.compile(r"[1-9]\d?")
_EXPLICIT_MARK_RE: Final = re.compile(r"\d+(?:[-.]\d+)+/\d+")


def _extract_circles(page: pymupdf.Page) -> list[tuple[tuple[float, float], float]]:
    """Найти замкнутые круглые контуры (полигональные и Безье) в видимых координатах страницы."""
    circles: list[tuple[tuple[float, float], float]] = []
    for path in page.get_cdrawings():
        if path.get("type") not in ("s", "fs"):
            continue
        items = path.get("items") or ()
        if not items:
            continue
        rect = pymupdf.Rect(path["rect"])
        max_dim = max(rect.width, rect.height)
        if max_dim <= 0:
            continue
        center = ((rect.x0 + rect.x1) / 2.0, (rect.y0 + rect.y1) / 2.0)
        radius = (rect.width + rect.height) / 4.0
        if radius <= 0:
            continue

        matched = False
        if len(items) >= 10 and all(item[0] == "l" for item in items):
            matched = all(
                abs(math.dist(item[1], center) - radius) < 0.04 * radius
                and math.dist(item[2], items[(i + 1) % len(items)][1]) < 0.05
                for i, item in enumerate(items)
            )
        elif len(items) >= 4 and all(item[0] == "c" for item in items):
            matched = abs(rect.width - rect.height) <= 0.05 * max_dim and all(
                math.dist(item[-1], items[(i + 1) % len(items)][1]) < 0.05
                for i, item in enumerate(items)
            )
        if not matched:
            continue
        vis_center = pymupdf.Point(center) * page.rotation_matrix
        cx_vis, cy_vis = float(vis_center.x), float(vis_center.y)
        if any(
            math.hypot(cx_vis - cx, cy_vis - cy) < 0.5
            and abs(radius - cr) <= 0.1 * max(radius, cr)
            for (cx, cy), cr in circles
        ):
            continue
        circles.append(((cx_vis, cy_vis), radius))
    return circles


def _detect_marks(
    page: pymupdf.Page,
) -> tuple[
    list[tuple[str, tuple[float, float]]], list[tuple[str, tuple[float, float]]]
]:
    """Извлечь номера комнат в кружках и явные квартирные марки в видимых координатах страницы."""
    circles = _extract_circles(page)
    raw_digits: list[tuple[str, tuple[float, float]]] = []
    seen_digits: list[tuple[str, tuple[float, float]]] = []
    explicit_marks: list[tuple[str, tuple[float, float]]] = []
    seen_explicit: set[tuple[str, float, float]] = set()

    for word in page.get_text("words"):
        wrect = (
            pymupdf.Rect(
                float(word[0]),
                float(word[1]),
                float(word[2]),
                float(word[3]),
            )
            * page.rotation_matrix
        )
        text = (
            str(word[4])
            .replace("\xad", "-")
            .replace("\u2013", "-")
            .replace("\u2014", "-")
        )
        char_dim = max(float(wrect.width), float(wrect.height))
        pt = (
            (float(wrect.x0) + float(wrect.x1)) / 2.0,
            (float(wrect.y0) + float(wrect.y1)) / 2.0,
        )
        if _CIRCLE_DIGIT_RE.fullmatch(text) and char_dim > 0:
            hits = [
                (center, r)
                for center, r in circles
                if math.hypot(pt[0] - center[0], pt[1] - center[1]) < r * 0.25
                and 0.4 * char_dim < r < 1.3 * char_dim
            ]
            if len(hits) == 1:
                circle_center = hits[0][0]
                if not any(
                    val == text
                    and math.hypot(circle_center[0] - ox, circle_center[1] - oy) <= 1.0
                    for val, (ox, oy) in seen_digits
                ):
                    seen_digits.append((text, circle_center))
                    raw_digits.append((text, circle_center))
        elif _EXPLICIT_MARK_RE.fullmatch(text):
            key = (text, round(pt[0], 1), round(pt[1], 1))
            if key not in seen_explicit:
                seen_explicit.add(key)
                explicit_marks.append((text, pt))

    return raw_digits, explicit_marks


def _zone_polygon(zone: object, width: float, height: float) -> Polygon | None:
    """Построить валидный полигон зоны в видимых координатах страницы или вернуть None."""
    if not isinstance(zone, dict):
        return None
    raw_points = zone.get("points")
    if not isinstance(raw_points, list) or len(raw_points) < 3:
        return None
    coords: list[tuple[float, float]] = []
    for pt in raw_points:
        if not isinstance(pt, (list, tuple)) or len(pt) < 2:
            return None
        try:
            x = float(pt[0]) * width
            y = float(pt[1]) * height
        except (TypeError, ValueError):
            return None
        if not (math.isfinite(x) and math.isfinite(y)):
            return None
        coords.append((x, y))
    try:
        poly = Polygon(coords)
    except (TypeError, ValueError, GEOSException):
        return None
    if not poly.is_valid or poly.is_empty:
        return None
    return poly


def audit_page(page: pymupdf.Page, zones_doc: dict[str, object]) -> dict[str, object]:
    """Проверить все полигоны zones.json на захват лишних номеров комнат или квартирных марок."""
    if zones_doc.get("schema") != ZONES_SCHEMA:
        raise ValueError(f"unsupported_zones_schema: {zones_doc.get('schema')}")
    raw_zones = zones_doc.get("zones")
    if not isinstance(raw_zones, list):
        raise TypeError("zones_must_be_list")

    width, height = float(page.rect.width), float(page.rect.height)
    digits, explicit_marks = _detect_marks(page)
    extra_by_index: dict[str, list[str]] = {}

    for index, zone in enumerate(raw_zones):
        poly = _zone_polygon(zone, width, height)
        if poly is None or not isinstance(zone, dict):
            continue

        kind = zone.get("kind")
        apartment_no = zone.get("apartment_no")
        room_mark = zone.get("room_mark")
        members = (
            [m.strip() for m in room_mark.split("+") if m.strip()]
            if isinstance(room_mark, str)
            else []
        )
        member_set = set(members)
        inside_digits = [num for num, pt in digits if poly.contains(Point(pt))]
        inside_explicit = [
            mark for mark, pt in explicit_marks if poly.contains(Point(pt))
        ]

        extras: list[str] = []
        if kind == "room_apartment":
            expected_digits = [m.rsplit("/", 1)[-1] for m in members if "/" in m]
            if expected_digits:
                expected_counts = Counter(expected_digits)
                actual_counts = Counter(inside_digits)
                for num, count in actual_counts.items():
                    allowed = expected_counts.get(num, 0)
                    if allowed == 0:
                        extras.append(num if count == 1 else f"{num} (×{count})")
                    elif count > allowed:
                        extras.append(f"{num} (×{count})")
            elif len(inside_digits) > 1:
                actual_counts = Counter(inside_digits)
                for num, count in actual_counts.items():
                    extras.append(num if count == 1 else f"{num} (×{count})")

            apt_prefix = (
                apartment_no.strip()
                if isinstance(apartment_no, str) and apartment_no.strip()
                else None
            )
            for mark in inside_explicit:
                is_foreign = (
                    mark not in member_set
                    if members
                    else (
                        mark.split("/", 1)[0].strip() != apt_prefix
                        if apt_prefix is not None
                        else True
                    )
                )
                if is_foreign and mark not in extras:
                    extras.append(mark)
        elif kind == "room_mop":
            for mark in inside_explicit:
                if mark not in extras:
                    extras.append(mark)

        if extras:
            extra_by_index[str(index)] = extras

    return {
        "schema": SCHEMA,
        "page_index": int(page.number),
        "circles_found": len(digits),
        "explicit_marks_found": len(explicit_marks),
        "extra_marks_by_index": extra_by_index,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pdf", type=Path, required=True)
    parser.add_argument("--page-index", type=int, required=True)
    parser.add_argument("--zones", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)

    zones_doc = json.loads(args.zones.read_text(encoding="utf-8"))
    with pymupdf.open(args.pdf) as doc:
        if not 0 <= args.page_index < len(doc):
            raise ValueError(f"invalid_page_index: {args.page_index}")
        report = audit_page(doc[args.page_index], zones_doc)

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(
        json.dumps(report, ensure_ascii=False, allow_nan=False), encoding="utf-8"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
