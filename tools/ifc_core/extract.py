"""Векторные доказательства CAD-PDF в пунктах неповёрнутой страницы PyMuPDF."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from hashlib import file_digest
from itertools import pairwise
from math import atan2, dist, floor, fsum, isclose, isfinite
from pathlib import Path
from typing import TYPE_CHECKING, Protocol, TypedDict

from .contracts import EvidenceRef, ExtractedSheet, Polygon2D, Segment2D

if TYPE_CHECKING:
    import pymupdf as fitz

Point = tuple[float, float]
Ring = tuple[Point, ...]
Box = tuple[float, float, float, float]
Edge = tuple[Point, Point]


class _Span(TypedDict):
    text: str
    bbox: Box


class _Line(TypedDict):
    spans: list[_Span]


class _Block(TypedDict, total=False):
    lines: list[_Line]


class _TextReader(Protocol):
    def __call__(self, output: str, *, flags: int) -> dict[str, list[_Block]]: ...


class _ImageReader(Protocol):
    def __call__(self, *, full: bool) -> Sequence[object]: ...


def _bbox(points: Ring) -> Box:
    xs, ys = zip(*points)
    return min(xs), min(ys), max(xs), max(ys)


def _evidence_bbox(bbox: Box) -> Box:
    """Дать линии ненулевую область ссылки, сохранив координаты самого отрезка."""
    x0, y0, x1, y1 = bbox
    dx = 1e-3 if x0 == x1 else 0.0
    dy = 1e-3 if y0 == y1 else 0.0
    return x0 - dx, y0 - dy, x1 + dx, y1 + dy


def _snap(segments: Sequence[Segment2D], tol: float) -> tuple[Segment2D, ...]:
    if not isfinite(tol) or tol < 0:
        raise ValueError("Допуск склейки должен быть конечным и неотрицательным")
    lines: list[tuple[Point, Point, str]] = []
    vertical: set[Point] = set()
    horizontal: set[Point] = set()
    for s in segments:
        a, b = (s.x0, s.y0), (s.x1, s.y1)
        if not all(map(isfinite, (*a, *b))) or dist(a, b) <= tol:
            continue
        lines.append((a, b, s.evidence_id))
        if a[0] == b[0]:
            vertical.update((a, b))
        if a[1] == b[1]:
            horizontal.update((a, b))

    # Ищем соседей и в смежных ячейках. Фиксированный центр группы исключает
    # стягивание длинной цепочки близких концов в одну вершину.
    grid: dict[tuple[int, int], list[Point]] = defaultdict(list)
    groups: dict[Point, list[Point]] = defaultdict(list)
    for p in sorted({p for a, b, _ in lines for p in (a, b)}):
        x, y = (floor(c / (tol or 1.0)) for c in p)
        nearby = (
            q
            for i in range(x - 1, x + 2)
            for j in range(y - 1, y + 2)
            for q in grid.get((i, j), ())
            if dist(p, q) <= tol
        )
        center = min(nearby, key=lambda q: dist(p, q), default=p)
        if center == p:
            grid[x, y].append(p)
        groups[center].append(p)

    snapped: dict[Point, Point] = {}
    for group in groups.values():
        # При зазоре на углу сохраняем оси вертикали и горизонтали.
        xs = [p for p in group if p in vertical] or group
        ys = [p for p in group if p in horizontal] or group
        vertex = fsum(p[0] for p in xs) / len(xs), fsum(p[1] for p in ys) / len(ys)
        for p in group:
            snapped[p] = vertex
    return tuple(
        Segment2D(*snapped[a], *snapped[b], eid)
        for a, b, eid in lines
        if snapped[a] != snapped[b]
    )


def _cross(a: Point, b: Point, c: Point) -> float:
    return (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])


def _edges(ring: Ring) -> Iterator[Edge]:
    return pairwise((*ring, ring[0]))


def _intersect(a: Point, b: Point, c: Point, d: Point) -> bool:
    for i in (0, 1):
        if max(a[i], b[i]) < min(c[i], d[i]) or max(c[i], d[i]) < min(a[i], b[i]):
            return False
    return (
        _cross(a, b, c) * _cross(a, b, d) <= 0
        and _cross(c, d, a) * _cross(c, d, b) <= 0
    )


def _contains(outer: Ring, inner: Ring) -> bool:
    x, y = inner[0]
    inside = False
    for a, b in _edges(outer):
        if (a[1] > y) != (b[1] > y) and x < a[0] + (y - a[1]) * (b[0] - a[0]) / (
            b[1] - a[1]
        ):
            inside = not inside
    return inside and not any(
        _intersect(a, b, c, d) for a, b in _edges(outer) for c, d in _edges(inner)
    )


def _cycles(edges: dict[Edge, set[str]]) -> Iterator[Ring]:
    # Обход грани по углу в каждой вершине работает и при ответвлениях.
    neighbors: dict[Point, list[Point]] = defaultdict(list)
    for a, b in edges:
        neighbors[a].append(b)
        neighbors[b].append(a)
    successor: dict[Edge, Point] = {}
    for p, points in neighbors.items():
        points.sort(key=lambda q: atan2(q[1] - p[1], q[0] - p[0]))
        for i, q in enumerate(points):
            successor[q, p] = points[i - 1]

    for a, b in tuple(successor):
        if (a, b) not in successor:
            continue
        path: list[Point] = [a]
        positions = {a: 0}
        while (a, b) in successor:
            c = successor.pop((a, b))
            if b in positions:
                # Обратный проход по хвосту даёт цикл из двух вершин.
                start = positions[b]
                if len(path) - start >= 3:
                    yield tuple(path[start:])
                while len(path) > start + 1:
                    del positions[path.pop()]
            else:
                positions[b] = len(path)
                path.append(b)
            a, b = b, c


def _simplify(ring: Ring) -> Ring:
    # После склейки убираем только коллинеарные стыки. Применение допуска
    # склейки ещё и к отклонению от хорды искажает площадь мелких граней.
    points: list[Point] = []
    for i, b in enumerate(ring):
        a, c = ring[i - 1], ring[(i + 1) % len(ring)]
        ux, uy = b[0] - a[0], b[1] - a[1]
        vx, vy = c[0] - b[0], c[1] - b[1]
        if ux * vx + uy * vy <= 0 or not isclose(ux * vy, uy * vx, abs_tol=1e-10):
            points.append(b)
    if len(points) < 3:
        return ()
    start = points.index(min(points))
    return tuple(points[start:] + points[:start])


@dataclass(frozen=True, slots=True)
class _Contour:
    ring: Ring
    area: float
    bbox: Box
    ids: frozenset[str]


def _polygons(
    segments: Sequence[Segment2D], *, frame_area_pt2: float | None = None
) -> tuple[Polygon2D, ...]:
    edges: dict[Edge, set[str]] = defaultdict(set)
    for s in segments:
        a, b = (s.x0, s.y0), (s.x1, s.y1)
        edges[min(a, b), max(a, b)].add(s.evidence_id)
    contours: list[_Contour] = []
    for cycle in _cycles(edges):
        ring = _simplify(cycle)
        if len(ring) < 3:
            continue
        # Убираем рамку до поиска вложений, иначе плита станет её отверстием.
        bbox = _bbox(ring)
        if frame_area_pt2 is not None:
            x0, y0, x1, y1 = bbox
            if (x1 - x0) * (y1 - y0) >= frame_area_pt2:
                continue
        area = fsum(_cross(ring[0], a, b) for a, b in _edges(ring)) / 2
        if area <= 0 or any(
            _intersect(a, b, c, d)
            for i, (a, b) in enumerate(_edges(ring))
            for j, (c, d) in enumerate(_edges(ring))
            if j > i + 1 and not (i == 0 and j == len(ring) - 1)
        ):
            continue
        ids = frozenset(
            eid for a, b in _edges(cycle) for eid in edges[min(a, b), max(a, b)]
        )
        contours.append(_Contour(ring, area, bbox, ids))

    # Родитель — наименьший строго объемлющий контур. На чётной глубине
    # снова получаем самостоятельное тело (остров внутри отверстия).
    contours.sort(key=lambda r: (r.bbox[0], -r.area, r.ring))
    active: list[_Contour] = []
    depths: dict[_Contour, int] = {}
    holes: dict[_Contour, list[_Contour]] = defaultdict(list)
    for contour in contours:
        x0, y0, x1, y1 = contour.bbox
        active = [r for r in active if r.bbox[2] > x0]
        parents = (
            r
            for r in active
            if r.bbox[0] < x0
            and r.bbox[1] < y0
            and r.bbox[2] > x1
            and r.bbox[3] > y1
            and _contains(r.ring, contour.ring)
        )
        parent = min(parents, key=lambda r: r.area, default=None)
        depths[contour] = 0 if parent is None else depths[parent] + 1
        if parent is not None and depths[contour] % 2:
            holes[parent].append(contour)
        active.append(contour)
    return tuple(
        Polygon2D(
            outer=r.ring,
            holes=tuple(h.ring[::-1] for h in holes[r]),
            evidence_ids=tuple(sorted(r.ids.union(*(h.ids for h in holes[r])))),
        )
        for r in contours
        if depths[r] % 2 == 0
    )


def reconstruct_polygons(
    segments: Sequence[Segment2D], tol_pt: float = 0.25
) -> tuple[Polygon2D, ...]:
    """Восстановить простые кольца без повторной конечной точки."""
    return _polygons(_snap(segments, tol_pt))


def _primitives(page: fitz.Page) -> Iterator[tuple[str, Ring] | None]:
    for drawing in page.get_drawings():
        for item in drawing["items"]:
            kind = item[0]
            if kind not in ("l", "re", "qu"):
                yield None
                continue
            shape = item[1]
            if kind == "l":
                yield "line", ((shape.x, shape.y), (item[2].x, item[2].y))
            else:
                points = (
                    (shape.tl, shape.tr, shape.br, shape.bl)
                    if kind == "re"
                    else (shape.ul, shape.ur, shape.lr, shape.ll)
                )
                yield (
                    "rect" if kind == "re" else "quad",
                    tuple((p.x, p.y) for p in points),
                )


def extract_pdf_page(
    pdf_path: Path,
    page_index: int = 0,
    revision_id: str = "rev-1",
    tol_pt: float = 0.25,
    *,
    frame_area_ratio: float | None = None,
) -> ExtractedSheet:
    """Индекс PDF начинается с нуля, номер листа и его источников — с единицы."""
    import pymupdf as fitz

    if page_index < 0:
        raise ValueError("Индекс страницы не может быть отрицательным")
    if frame_area_ratio is not None and not 0 < frame_area_ratio <= 1:
        raise ValueError(
            "Порог площади рамки должен быть больше нуля и не больше единицы"
        )
    page_number = page_index + 1
    with pdf_path.open("rb") as source:
        digest = file_digest(source, "sha256").hexdigest()
    evidences: list[EvidenceRef] = []
    lines: list[Segment2D] = []
    dropped_curves = 0

    def record(kind: str, bbox: Box, text: str | None = None) -> str:
        eid = f"{digest}:{revision_id}:{page_number}:{len(evidences)}"
        evidences.append(
            EvidenceRef(
                eid, digest, revision_id, page_number, _evidence_bbox(bbox), kind, text
            )
        )
        return eid

    open_pdf: Callable[[Path], fitz.Document] = fitz.open
    with open_pdf(pdf_path) as doc:
        page: fitz.Page = doc.load_page(page_index)
        rect = page.rect * page.derotation_matrix
        get_images: _ImageReader = page.get_images
        raster_images = len(get_images(full=True))
        for primitive in _primitives(page):
            if primitive is None:
                dropped_curves += 1
                continue
            kind, points = primitive
            eid = record(kind, _bbox(points))
            pairs = pairwise(points) if kind == "line" else _edges(points)
            lines.extend(Segment2D(*a, *b, eid) for a, b in pairs)
        flags = fitz.TEXTFLAGS_DICT & ~fitz.TEXT_PRESERVE_IMAGES
        get_text: _TextReader = page.get_text
        for block in get_text("dict", flags=flags)["blocks"]:
            for line in block.get("lines", ()):
                for span in line["spans"]:
                    record("text", span["bbox"], span["text"])
    segments = _snap(lines, tol_pt)
    frame_area = (
        None
        if frame_area_ratio is None
        else rect.width * rect.height * frame_area_ratio
    )
    return ExtractedSheet(
        digest,
        revision_id,
        page_number,
        rect.width,
        rect.height,
        segments,
        _polygons(segments, frame_area_pt2=frame_area),
        tuple(evidences),
        dropped_curves=dropped_curves,
        raster_images=raster_images,
    )


def render_crop_png(
    pdf_path: Path, page_index: int, bbox_pt: Box, dpi: int = 150
) -> bytes:
    """Вырезать область ссылки в координатах PDF по индексу evidence.page - 1."""
    import pymupdf as fitz

    if dpi <= 0 or not all(map(isfinite, bbox_pt)):
        raise ValueError("Некорректное разрешение или координаты фрагмента")
    open_pdf: Callable[[Path], fitz.Document] = fitz.open
    rect: Callable[[Box], fitz.Rect] = fitz.Rect
    encode: Callable[[fitz.Pixmap, str], bytes] = fitz.Pixmap.tobytes
    with open_pdf(pdf_path) as doc:
        page: fitz.Page = doc.load_page(page_index)
        clip = (rect(bbox_pt) * page.rotation_matrix) & page.rect
        if clip.is_empty:
            raise ValueError("Фрагмент не пересекает страницу")
        return encode(page.get_pixmap(clip=clip, dpi=dpi), "png")
