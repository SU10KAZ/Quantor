"""Локальный протокол сверки. Один ключ на факт, а не на каждый типовой этаж."""

from __future__ import annotations

import hashlib
import json
import math
from collections import Counter
from pathlib import Path
from typing import NotRequired, TypedDict

import pymupdf
from shapely.geometry.base import BaseGeometry
from site_ortho import Basis, Delta, Rect, drawing


class Citation(TypedDict):
    page: int
    quote: str
    region: NotRequired[str]
    region_id: NotRequired[str]


class Finding(TypedDict):
    id: str
    code: str
    priority: str
    view: str
    grid: str
    page: int
    bounds_pt: Rect | None
    model_bounds_m: Rect | None
    detail: str
    levels_mm: list[int]
    target: str
    measurement: dict[str, int | float | str] | None


class AuditView(TypedDict):
    page: int
    grid: str
    levels_mm: list[int]
    bounds_pt: Rect
    data: dict[str, object]
    basis: NotRequired[Basis]


def _model_bounds(page: pymupdf.Page, basis: Basis, bounds: Rect) -> Rect:
    """Рамка для локализации, а не новый контур элемента или обмер."""
    dx, dy = basis["offset_mm"]
    k = basis["mm_per_pt"]
    raw = pymupdf.Rect(bounds) * page.derotation_matrix
    if basis["rotation"] == 90:
        width = basis["size_pt"][0]
        a, b, c, d = width - raw.y1, raw.x0, width - raw.y0, raw.x1
    else:
        a, b, c, d = raw
    return (
        round((a * k + dx) / 1000, 5),
        round((dy - d * k) / 1000, 5),
        round((c * k + dx) / 1000, 5),
        round((dy - b * k) / 1000, 5),
    )


_PRIORITY = {
    "axis_conflict": "conflict",
    "axis_isolated": "gap",
    "axis_gap": "gap",
    "source_only": "conflict",
    "model_only": "conflict",
    "outside_view": "conflict",
    "ocr_conflict": "conflict",
    "section_top": "conflict",
    "height": "conflict",
    "passport": "conflict",
    "chain_conflict": "conflict",
    "overlap": "conflict",
    "partition": "conflict",
    "hole_count": "conflict",
    "missing_plan": "gap",
    "no_section": "gap",
    "unmarked_z": "gap",
    "no_thickness": "gap",
    "no_height": "gap",
    "no_model": "gap",
    "unassigned": "gap",
    "partial_depth": "gap",
    "fragment": "gap",
    "section_scope": "gap",
    "missing_floor": "gap",
    "schedule_scope": "gap",
}


class Register:
    def __init__(
        self, pdf: pymupdf.Document, digest: str, masks: str, directory: Path | None
    ) -> None:
        self.pdf = pdf
        self.digest = digest
        self.masks = masks
        self.directory = directory
        self.issues: dict[str, Finding] = {}
        self.pages: dict[int, dict[str, object]] = {}
        self.views: dict[str, AuditView] = {}
        self.layers: dict[str, list[dict[str, object]]] = {}
        self.sources: dict[int, list[Citation]] = {}
        self.context: dict[str, list[Citation]] = {}
        self.checks: Counter[str] = Counter()
        self.files: dict[str, str] = {}
        if directory is not None:
            directory.mkdir()

    def sheet(self, n: int) -> pymupdf.Page:
        if not 1 <= n <= len(self.pdf):
            raise ValueError("invalid_source_page")
        return self.pdf[n - 1]

    def view(
        self,
        key: str,
        page: int,
        grid: str,
        levels: list[int],
        crop: Rect | None = None,
    ) -> None:
        if key in self.views:
            raise ValueError("duplicate_audit_view")
        sheet = self.sheet(page)
        if page not in self.pages and self.directory is not None:
            rect = sheet.rect
            self.pages[page] = {
                "size_pt": [rect.width, rect.height],
                "image": f"{self.directory.name}/{page}.png",
            }
        self.views[key] = {
            "page": page,
            "grid": grid,
            "levels_mm": sorted(set(levels)),
            "bounds_pt": crop or tuple(sheet.rect),
            "data": {},
        }
        self.layers[key] = []

    def layer(self, key: str, kind: str, shape: BaseGeometry) -> None:
        if not shape.is_empty:
            self.layers[key].append({"kind": kind, "parts": drawing(shape)})

    def add(
        self,
        key: str,
        code: str,
        detail: str,
        bounds: Rect | None = None,
        *,
        levels: list[int] | None = None,
        target: str = "",
        measurement: dict[str, int | float | str] | None = None,
    ) -> None:
        view = self.views[key]
        grid, page = str(view["grid"]), view["page"]
        tops = view["levels_mm"] if levels is None else levels
        if bounds:
            if not all(map(math.isfinite, bounds)):
                raise ValueError("invalid_issue_location")
            a, b, c, d = (round(v, 3) for v in bounds)
            bounds = a, b, c, d
        # Ключ не зависит от пути к файлу, порядка входов, текста и времени.
        source = (self.digest, grid, key, page, code, target, bounds)
        uid = hashlib.sha256(json.dumps(source).encode()).hexdigest()[:24]
        if uid in self.issues:
            item = self.issues[uid]
            if item["detail"] != detail or item["measurement"] != measurement:
                raise ValueError("ambiguous_issue_key")
            item["levels_mm"] = sorted(set(item["levels_mm"]) | set(tops))
            return
        self.issues[uid] = {
            "id": uid,
            "view": key,
            "grid": grid,
            "page": page,
            "code": code,
            "priority": _PRIORITY.get(code, "review"),
            "bounds_pt": bounds,
            "model_bounds_m": _model_bounds(self.sheet(page), view["basis"], bounds)
            if bounds and "basis" in view
            else None,
            "detail": detail,
            "target": target,
            "measurement": measurement,
            "levels_mm": sorted(set(tops)),
        }

    def delta(
        self, key: str, change: Delta, target: str, levels: list[int] | None = None
    ) -> None:
        self.add(
            key,
            change.kind,
            change.detail,
            change.bounds,
            target=target,
            levels=levels,
            measurement=change.measurement,
        )

    def render_pages(self) -> None:
        """Сначала конфликты и пробелы. Все проверки уже завершены."""
        if self.directory is None:
            return
        order = {"conflict": 0, "gap": 1, "review": 2}
        ranks = dict.fromkeys(self.pages, 3)
        for issue in self.issues.values():
            page = issue["page"]
            ranks[page] = min(ranks[page], order[issue["priority"]])
        for page in sorted(self.pages, key=lambda n: (ranks[n], n)):
            sheet = self.sheet(page)
            rate = min(1.5, 2100 / max(sheet.rect.width, sheet.rect.height))
            pix = sheet.get_pixmap(
                matrix=pymupdf.Matrix(rate, rate),
                colorspace=pymupdf.csGRAY,
                annots=False,
            )
            pix.save(self.directory / f"{page}.png")

    def result(self) -> dict[str, object]:
        findings = sorted(self.issues.values(), key=lambda i: (i["page"], i["id"]))
        return {
            "pdf": self.digest,
            "masks": self.masks,
            "accepted": False,
            "inputs": self.files,
            "pages": self.pages,
            "views": self.views,
            "layers": self.layers,
            "sources": self.sources,
            "context": self.context,
            "checks": dict(self.checks),
            "counts": dict(Counter(i["code"] for i in findings)),
            "issues": findings,
        }
