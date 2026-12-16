"""Контуры отдельных видов без общей сетки. Только на сверку, без сборки и объёмов."""

from __future__ import annotations

import json
import re
from collections import defaultdict
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

import pymupdf
from cad_monolith.geometry_source import probe
from monolith_site import column_size, parts, polygons
from monolith_view_masks import window
from shapely import Point, box, union_all
from shapely.affinity import scale
from shapely.geometry.base import BaseGeometry
from site_elevation import lines
from site_fragment_scale import evidence
from site_layers import _words
from site_pair_masks import _rotated_samples
from site_sections import Word, paired_depths, stamped

type Paints = list[tuple[int, BaseGeometry]]
_ROOF = re.compile(r"Схема расположения плит покрытия (\d+ этажа)", re.IGNORECASE)
_COLUMN = re.compile(r"[КП](\d{2})[.](\d{2,3})")


def _views(page: pymupdf.Page, plan: dict) -> list[dict]:
    """Верхняя схема может не иметь собственной записи осей. Проверяем её заново."""
    titles = lines(page)
    views = [v for v in plan["axes"] if v["title"]]
    if len(views) == 1 and "парапетов" in views[0]["title"].lower():
        left, top, right, _ = views[0]["bounds_norm"]
        options = [
            title
            for title, (x, y, u, v) in titles
            if (m := _ROOF.fullmatch(title))
            and all(
                re.search(rf"(?<!\d){m[1]}\b", t)
                for t in (plan["schedule"]["quote"], views[0]["title"])
            )
            and left * page.rect.width < x < u < right * page.rect.width
            and 0 <= y < v < top * page.rect.height
        ]
        if len(options) == 1:
            views.append(
                {"title": options[0], "bounds_norm": [left, 0, right, top], "roi": None}
            )
    result = []
    for v in views:
        title = v["title"]
        if "парапет" in title.lower() or not re.match(
            r"Схема расположения (?:фундаментных плит|плит |вертикальных |рампы )",
            title,
            re.IGNORECASE,
        ):
            continue
        x, y, u, b = v["bounds_norm"]
        rect = pymupdf.Rect(
            x * page.rect.width,
            y * page.rect.height,
            u * page.rect.width,
            b * page.rect.height,
        )
        if sum(t == title and pymupdf.Rect(r) in rect for t, r in titles) == 1:
            result.append(v)
    return result


def _contours(
    paints: Paints,
    samples: list[tuple[int, tuple[float, float, float, float]]],
    region: BaseGeometry,
    words: list[Word],
    rotation: int,
    vertical: bool,
    k: float | None,
) -> list[dict]:
    # Не назначаем класс по частоте цвета, не режем заливку на границе окна.
    groups: dict[int, list[BaseGeometry]] = defaultdict(list)
    for gray, shape in paints:
        if region.contains_properly(shape) and (gray, shape.bounds) not in samples:
            groups[gray].append(shape)
    legend = {g for g, _ in samples}
    sizes = [
        sorted([int(m[1]) * 10, int(m[2]) * 10])
        for x, y, t in words
        if (m := _COLUMN.fullmatch(t)) and region.contains(Point(x, y))
    ]
    result = []
    for gray, shapes in sorted(groups.items()):
        for p in polygons(union_all(shapes)):
            labels: list[tuple[int, int]] = []
            if vertical:
                if gray in legend:
                    source = "legend"
                elif (
                    k and sizes and column_size(scale(p, k / 1000, k / 1000), sizes, 12)
                ):
                    source = "section_size_only"
                elif not legend and p.area < 0.3 * p.envelope.area:
                    source = "unclassified"
                else:
                    continue
            else:
                labels = paired_depths(words, p, rotation)
                if not labels:
                    continue
                source = "paired_labels"
            result.append(
                {"gray": gray, "source": source, "labels": labels, "parts_pt": parts(p)}
            )
    return result


def _page(page: pymupdf.Page, plan: dict) -> list[dict]:
    views = _views(page, plan)
    if not views:
        return []
    wins = [window(page, v["bounds_norm"]) for v in views]
    q = probe(page, window(page, [0, 0, 1, 1]))
    paints = [(p.gray, p.shape) for p in q.paints]
    words = _words(page)
    try:
        samples = _rotated_samples(page, paints)
    except ValueError:
        # Не принимать за конструкцию даже сам образец спорной легенды.
        return []
    result = []
    for i, (view, win) in enumerate(zip(views, wins, strict=True)):
        other = [w for j, w in enumerate(wins) if j != i]
        local = evidence(page, win, other)
        k = local["local_mm_per_pt"]
        vertical = "вертикальных" in view["title"].lower()
        region = box(*win).difference(union_all([box(*w) for w in other]))
        contours = _contours(
            paints,
            samples,
            region,
            words,
            page.rotation,
            vertical,
            k if isinstance(k, float) else None,
        )
        result.append(
            {
                "roi": view["roi"],
                "title": view["title"],
                "bounds_norm": view["bounds_norm"],
                "rotation": page.rotation,
                "scale": local,
                "vertical": vertical,
                "source": q.source,
                "unsupported": q.unsupported,
                "invalid_light_fills": q.invalid_light_fills,
                "contours": contours,
            }
        )
    return result


def run(pdf: Path, passport: Path, digest: str, snapshot: str, out: Path) -> int:
    data = json.loads(passport.read_bytes())
    if (
        data["pdf_revision"] != str(uuid5(NAMESPACE_URL, digest))
        or data["masks_sha256"] != snapshot
    ):
        raise ValueError("different_fragment_revision")
    pages = {}
    held = {}
    with pymupdf.open(pdf) as doc:
        for key, plan in data["plans"].items():
            if not plan["axes"] or not plan["schedule"]:
                continue
            n = int(key)
            schedule = plan["schedule"]
            if (
                not 1 <= n <= len(doc)
                or schedule["target"] != n
                or not stamped(doc[n - 1], schedule)
            ):
                held[key] = "missing_pdf_stamp"
                continue
            views = _page(doc[n - 1], plan)
            if any(v["contours"] for v in views):
                pages[key] = views
            else:
                held[key] = "no_local_contours"
    out.write_text(
        json.dumps(
            {
                "version": "site.fragments.v1",
                "accepted": False,
                "pdf": digest,
                "masks": snapshot,
                "pages": pages,
                "held": held,
            },
            allow_nan=False,
        ),
        encoding="utf-8",
    )
    return len(pages)
