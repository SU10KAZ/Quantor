"""Контроль уже сериализованных вырезов перед сохранением отчёта исполнителем."""

import hashlib
import json
from pathlib import Path
from typing import cast

import pymupdf as pdf
from shapely import Polygon, box
from shapely.affinity import affine_transform

from frame_review import holes
from frame_review.pixels import Tile, mosaic, placements
from frame_review.review import MAX_BYTES, Record, Rings, records


def verify_hole(page: pdf.Page, tiles: list[Tile], candidate: Record) -> None:
    """По опубликованной границе вновь находим четыре стороны и требуем все предупреждения."""
    (old,) = cast(Rings, candidate["original"])
    (new,) = cast(Rings, candidate["variant"])
    cut, trial = Polygon(old), Polygon(new)
    if not cut.is_valid or not trial.is_valid or not trial.equals(trial.envelope):
        raise ValueError("rectangle")
    x, y, u, v = cut.bounds
    area = box(x - 6, y - 6, u + 6, v + 6)
    selected = [tile for tile in tiles if area.intersects(box(*tile.bounds))]
    rgb, rate, _ = mosaic(page, selected, area)
    a, b = area.bounds[:2]
    source = affine_transform(cut, [rate, 0, 0, rate, -a * rate, -b * rate])
    rect = holes.inspect(rgb, source)
    left, top, right, bottom = rect
    if trial.bounds != (
        a + left / rate,
        b + top / rate,
        a + right / rate,
        b + bottom / rate,
    ):
        raise ValueError("different_strokes")
    expected = ["ink"] if holes.check_material(rgb, source, rect) else []
    margin = 2 / rate
    x, y, u, v = trial.bounds
    support = box(x - margin, y - margin, u + margin, v + margin)
    sources = [box(*t.bounds) for t in selected if support.intersects(box(*t.bounds))]
    if len(sources) != 1 or not sources[0].covers(support):
        expected.append("seam")
    if candidate["risks"] != expected:
        raise ValueError("warnings")


def verify(folder: Path) -> None:
    with (folder / "review.json").open("rb") as stream:
        raw = stream.read(MAX_BYTES + 1)
    if len(raw) > MAX_BYTES:
        raise ValueError("budget")
    entries = records(json.loads(raw)["entries"])
    proposals = records([e["proposal"] for e in entries])
    cuts = [p for p in proposals if p["schema"] == "review.hole.v1"]
    if not cuts:
        return
    if len(cuts) > 64:
        raise ValueError("budget")
    data = json.loads((folder / "input.json").read_bytes())
    with pdf.open(folder / "input.pdf") as doc:
        page = doc[data["page"]["page_index"] - 1]
        tiles = placements(page)
        for candidate in cuts:
            verify_hole(page, tiles, candidate)
    (folder / "review.sha256").write_bytes(hashlib.sha256(raw).hexdigest().encode("ascii"))
