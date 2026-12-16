"""Локальные свидетельства из оригинала PDF и распознанных документов ревизии."""

from __future__ import annotations

import re
from collections import defaultdict

import pymupdf
from cad_monolith.geometry_source import probe
from monolith_site import geometry
from shapely import union_all
from shapely.geometry import Polygon, box
from shapely.geometry.base import BaseGeometry
from site_elevation import lines, marks
from site_layers import _words
from site_ortho import back, visual
from site_pair_masks import _recover
from site_sections import _Z, _mm, paired_depths, stamped


def verify_floor(page: pymupdf.Page, plan: dict, item: dict) -> list[str]:
    """Штамп и записка обязательны; общая строка не отменяет частное исключение."""
    facts = item["facts"]
    z, depth, floor = item["top_mm"], item["thickness_mm"], item["floor"]
    if (
        len(plan["stamps"]) != 1
        or plan["issues"]
        or any(f["status"] == "conflict" or f["floor"] != floor for f in facts)
        or not any(f["kind"] == "title" and f["status"] == "match" for f in facts)
        or not any(
            f["kind"] == "slab_note"
            and f["status"] == "match"
            and f["thickness_mm"] == depth
            and f["top_mm"] in (None, z)
            for f in facts
        )
    ):
        raise ValueError("ocr_scope")
    code, sheet, _ = plan["stamps"][0]["quote"].split(" | ", 2)
    text = lines(page)
    corner = [
        (s, b)
        for s, b in text
        if b[0] > page.rect.width * 0.75 and b[1] > page.rect.height * 0.85
    ]
    numbers = [
        t
        for s, (x, y, u, v) in corner
        if s == "Лист"
        for t, (a, b, c, _) in corner
        if t.isdecimal() and x <= (a + c) / 2 <= u and v < b < v + 3 * (v - y)
    ]
    if (
        numbers != [sheet]
        or sum(t == code for t, _ in corner) != 1
        or not any(
            re.search(rf"\bкорпус\s+{re.escape(item['grid'])}\b", t, re.IGNORECASE)
            for t, _ in corner
        )
    ):
        raise ValueError("pdf_stamp")
    slab = back(geometry(item["geometry"]["slabs_m"]), item["frame"], page)
    centers = [(s, box(*b).centroid) for s, b in text]
    titles = [
        int(m[1])
        for s, p in centers
        if p.y < slab.bounds[1]
        and slab.bounds[0] < p.x < slab.bounds[2]
        and (m := re.search(r"^План плиты .+?\+?(\d+)-го этажа", s, re.IGNORECASE))
    ]
    if titles != [floor]:
        raise ValueError("pdf_floor")
    labels = []
    for s, p in centers:
        m = re.fullmatch(r"(?:тщ\.|толщина) плиты (\d+) мм", s, re.IGNORECASE)
        if not m or not slab.covers(p):
            continue
        hits = [
            t
            for t, q in centers
            if _Z.fullmatch(t)
            and abs(p.x - q.x) <= 3
            and 6 <= p.y - q.y <= 20
            and slab.covers(q)
        ]
        if len(hits) != 1 or _mm(hits[0]) != z or int(m[1]) != depth:
            raise ValueError("pdf_depth")
        labels.append(f"{hits[0]} · {s}")
    if not labels:
        raise ValueError("no_local_label")
    return labels


def intermediate(pdf: pymupdf.Document, passport: dict, row: dict) -> dict:
    """Достаточно для снятия сквозной связи, недостаточно для назначения опор."""
    n = int(row["slab_view"].split(".")[0])
    page = pdf[n - 1]
    entry = passport["plans"][str(n)]["schedule"]
    if (
        not entry
        or not stamped(page, entry)
        or entry["floors"] != [int(row["label"].split()[-1])]
    ):
        raise ValueError("roof_scope")
    titles = {
        _mm(m[1]): t
        for t, _ in lines(page)
        if (
            m := re.fullmatch(
                r"Схема расположения плиты покрытия на отм\.\s*([+−-]\d{1,3}[.,]\d{3})",
                t,
                re.IGNORECASE,
            )
        )
    }
    words = _words(page)
    src = probe(page, tuple(page.rect * page.derotation_matrix))
    if src.unsupported or src.invalid_light_fills or src.tile_count:
        raise ValueError("roof_paint")
    for paint in src.paints:
        if not 205 <= paint.gray <= 243:
            continue
        pairs = paired_depths(words, paint.shape, page.rotation)
        if len(pairs) != 1:
            continue
        z, depth = pairs[0]
        if (
            z not in titles
            or not row["top_mm"] < z - depth < z < row["vertical_top_mm"]
        ):
            continue
        for sec in passport["sections"]:
            section = pdf[sec["target"] - 1]
            if sec["code"] != entry["code"] or not stamped(section, sec):
                continue
            if {z, row["top_mm"]} <= {m.z for m in marks(section)}:
                return {
                    "page": n,
                    "title": titles[z],
                    "top_mm": z,
                    "thickness_mm": depth,
                    "bounds_pt": visual(paint.shape, page).bounds,
                    "section": sec,
                    "schedule": entry,
                }
    raise ValueError("unconfirmed_intermediate")


def depth_evidence(page: pymupdf.Page, data: dict, issue: dict) -> dict:
    """Поиск чужой парной марки на том же листе и конкурирующих цепочек."""
    ref = issue["view"].split(":")[1]
    scene = data["pair_scenes"]["pairs"]
    slab = back(
        geometry(scene["views"][ref]["slabs_m"]), data["pairs"]["views"][ref], page
    )
    words = _words(page)
    other = []
    for paint in probe(page, tuple(page.rect * page.derotation_matrix)).paints:
        if not 205 <= paint.gray <= 243:
            continue
        shape = visual(paint.shape, page)
        if shape.intersection(slab).area > 1e-6:
            continue
        for z, depth in paired_depths(words, paint.shape, page.rotation):
            if z in issue["levels_mm"]:
                other.append(
                    {"top_mm": z, "thickness_mm": depth, "bounds_pt": shape.bounds}
                )
    chains = data["pair_review"]["section_chains"]
    sizes = {
        hi["top_mm"]: sorted(
            {
                c["short_mm"]
                for group in chains.values()
                for c in group
                if c["mark_mm"] == lo["top_mm"]
                and c["short_mm"] + c["long_mm"] == hi["top_mm"] - lo["top_mm"]
            }
        )
        for lo, hi in zip(scene["levels"][:-1], scene["levels"][1:], strict=True)
        if hi["slab_view"] == ref
    }
    return {"other_fills": other, "chains_mm": sizes}


def _white_rect(path: dict) -> bool:
    if (
        path["type"] != "f"
        or path["fill_opacity"] != 1
        or min(path["fill"] or [0]) < 0.999
    ):
        return False
    items = path["items"]
    if len(items) == 1 and items[0][0] == "re":
        return True
    return (
        len(items) == 4
        and all(
            t[0] == "l" and t[2] == items[(i + 1) % 4][1] for i, t in enumerate(items)
        )
        and Polygon([t[1] for t in items]).equals(box(*path["rect"]))
    )


def backdrops(page: pymupdf.Page, issues: list[dict]) -> dict[str, dict]:
    """Белый прямоугольник поверх реальной краски, затем печать марки внутри него."""
    paths = page.get_cdrawings()
    white = [
        (p["seqno"], box(*(pymupdf.Rect(p["rect"]) * page.rotation_matrix)))
        for p in paths
        if _white_rect(p)
    ]
    if not white:
        return {}
    source = probe(page, tuple(page.rect * page.derotation_matrix))
    if source.invalid_light_fills or source.tile_count:
        return {}
    paints = [
        (p.gray, visual(p.shape, page)) for p in source.paints if 205 <= p.gray <= 243
    ]
    if source.unsupported:
        try:
            paints.extend(
                (g, visual(s, page)) for g, s in _recover(page, source.unsupported)
            )
        except ValueError:
            return {}
    trace = []
    for span in page.get_texttrace():
        if span["type"] != 0 or span["opacity"] != 1:
            continue
        text = "".join(chr(c[0]) for c in span["chars"])
        if not re.fullmatch(r"(?:[tT]=\d{2,4}|[+−-]\d{1,3}[.,]\d{3})+", text):
            continue
        for char in span["chars"]:
            p = box(*(pymupdf.Rect(char[3]) * page.rotation_matrix)).centroid
            trace.append((span["seqno"], text, p))
    labels: list[tuple[BaseGeometry, str, int]] = []
    for seq, rect in white:
        if not 5 <= rect.bounds[3] - rect.bounds[1] <= 24 or rect.area > 1500:
            continue
        hits = [(t, p) for order, t, p in trace if seq < order and rect.contains(p)]
        if len(hits) >= 4 and len({t for t, _ in hits}) == 1:
            labels.append((rect, hits[0][0], seq))
    result = {}
    for issue in issues:
        area = box(*issue["bounds_pt"])
        matches = [(r, t, s) for r, t, s in labels if r.intersection(area).area]
        if not matches or not union_all([r for r, _, _ in matches]).covers(area):
            continue
        tone = issue["measurement"]["tone"]
        if not any(abs(g - tone) <= 1 and shape.covers(area) for g, shape in paints):
            continue
        order = min(s for _, _, s in matches)
        if not any(
            p["seqno"] < order
            and p.get("fill")
            and all(abs(c * 255 - tone) <= 1 for c in p["fill"])
            and box(*(pymupdf.Rect(p["rect"]) * page.rotation_matrix)).covers(area)
            for p in paths
            if p["type"] in ("f", "fs")
        ):
            continue
        result[issue["id"]] = {
            "labels": sorted({t for _, t, _ in matches}),
            "white_seq": order,
        }
    return result


def schedule_evidence(page: pymupdf.Page, request: dict, book: dict, key: str) -> dict:
    """Отделяем марки вне собираемой секции от размеров слитных следов."""
    records = request["columns"][str(page.number + 1)]
    refs = book["views"][key]["data"]["repeats"]
    scopes = [box(*book["views"][f"pairs:{ref}"]["bounds_pt"]) for ref in refs]
    locations: dict[str, list] = defaultdict(list)
    for t, b in lines(page):
        locations[t].append(b)
    result = {}
    for record in records:
        mark = record["mark"]
        a, b = sorted(record["size"])
        positions = locations[mark]
        inside = [
            r for r in positions if any(s.covers(box(*r).centroid) for s in scopes)
        ]
        result[f"{record['kind']}/{a}x{b}"] = {
            "record": record,
            "inside": inside,
            "other_positions": [r for r in positions if r not in inside],
        }
    return result
