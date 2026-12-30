"""Кандидаты отметок и марок по тексту и расстоянию на одном листе."""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from math import dist

from .contracts import EvidenceRef

_ELEVATION = re.compile(r"(?:([+±−-])\s*|(?<![\w.,+±−-]))(\d+)[,.](\d{3})(?!\d)")
_MARK = re.compile(r"(?<!\w)Пм?\s*[-‐‑–]?\s*\d+(?!\w)", re.IGNORECASE)
_THICKNESS = re.compile(
    r"(?<!\w)(?:[ht]\s*=|толщ(?:\.|ина)?\s*=?)\s*(\d+)(?:\s*(?:мм|mm))?(?!\w|[.,]\d)",
    re.IGNORECASE,
)
_Page = tuple[str, str, int]
_Label = tuple[EvidenceRef, str]


@dataclass(frozen=True, slots=True)
class CandidateLevel:
    elevation_mm: int
    mark: str | None
    evidence_ids: tuple[str, ...]


def _elevations(text: str) -> Iterator[int]:
    for match in _ELEVATION.finditer(text):
        sign, metres, fraction = match.groups()
        mm = int(metres) * 1000 + int(fraction)
        if sign != "±" or mm == 0:
            yield -mm if sign in ("-", "−") else mm


def parse_elevation_mm(text: str) -> int | None:
    return next(_elevations(text), None)


def parse_slab_mark(text: str) -> str | None:
    match = _MARK.search(text)
    if match is None:
        return None
    return re.sub(r"[‐‑–]", "-", re.sub(r"\s+", "", match.group()))


def parse_slab_thickness_mm(text: str) -> int | None:
    """Прочитать явно подписанную толщину в целых миллиметрах."""
    match = _THICKNESS.search(text)
    if match is None:
        return None
    value = int(match[1])
    return value if value > 0 else None


def evidence_center(evidence: EvidenceRef) -> tuple[float, float]:
    x0, y0, x1, y1 = evidence.bbox_pt
    return (x0 + x1) / 2, (y0 + y1) / 2


def _page(evidence: EvidenceRef) -> _Page:
    return evidence.document_sha256, evidence.revision_id, evidence.page


def slab_labels(evidences: Sequence[EvidenceRef]) -> Iterator[_Label]:
    for evidence in evidences:
        mark = parse_slab_mark(evidence.source_text or "")
        if mark:
            yield evidence, mark


def nearest_label(
    point: tuple[float, float],
    labels: Sequence[_Label],
    *,
    max_distance_pt: float | None = None,
) -> _Label | None:
    label = min(
        labels,
        key=lambda item: (dist(point, evidence_center(item[0])), item[0].id),
        default=None,
    )
    if (
        label is not None
        and max_distance_pt is not None
        and dist(point, evidence_center(label[0])) > max_distance_pt
    ):
        return None
    return label


def find_elevation_candidates(
    evidences: Sequence[EvidenceRef], marks: Sequence[str] | None = None
) -> tuple[CandidateLevel, ...]:
    """Для повторов отметки сохраняем все ссылки и ближайшую допустимую марку."""
    allowed = None if marks is None else {m.casefold() for m in marks}
    labels: dict[_Page, list[_Label]] = defaultdict(list)
    for evidence, mark in slab_labels(evidences):
        if allowed is None or mark.casefold() in allowed:
            labels[_page(evidence)].append((evidence, mark))

    # Один и тот же уровень у разных плит не делает их источники общими.
    levels: dict[tuple[int, _Page, str], set[str]] = defaultdict(set)
    spelling: dict[tuple[_Page, str], str] = {}
    for evidence in evidences:
        values = tuple(_elevations(evidence.source_text or ""))
        if not values:
            continue
        page = _page(evidence)
        label = nearest_label(evidence_center(evidence), labels[page])
        key = label[1].casefold() if label else ""
        if label:
            spelling.setdefault((page, key), label[1])
        for value in values:
            ids = levels[value, page, key]
            ids.add(evidence.id)
            if label:
                ids.add(label[0].id)
    return tuple(
        CandidateLevel(value, spelling.get((page, key)), tuple(sorted(ids)))
        for (value, page, key), ids in sorted(levels.items())
    )
