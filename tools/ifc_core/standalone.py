"""Автономная сборка плит из векторных листов PDF с явным масштабом."""

from collections import Counter, defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from itertools import combinations
from math import isfinite
from pathlib import Path

from .candidates import (
    CandidateLevel,
    evidence_center,
    find_elevation_candidates,
    nearest_label,
    parse_slab_thickness_mm,
    slab_labels,
)
from .contracts import ElementCandidate, ElevationCandidate, ExtractedSheet, Polygon2D
from .extract import Ring, extract_pdf_page
from .ifc_io import IfcOpenShellVerifier, StepIfcWriter, ViewDefinition
from .pipeline import CorePipeline, PipelineOutput
from .resolver import ResolverAdapter, merge_ids, normalize_mark


@dataclass(frozen=True, slots=True)
class _PdfExtractor:
    path: Path
    page_indices: Sequence[int]
    revision_id: str

    def extract(self) -> tuple[ExtractedSheet, ...]:
        return tuple(
            extract_pdf_page(self.path, index, self.revision_id, frame_area_ratio=0.9)
            for index in self.page_indices
        )


def _scaled(polygon: Polygon2D, scale: float, height_pt: float) -> Polygon2D:
    def ring_mm(ring: Ring) -> Ring:
        return tuple((x * scale, (height_pt - y) * scale) for x, y in ring)

    return Polygon2D(
        ring_mm(polygon.outer),
        tuple(ring_mm(hole) for hole in polygon.holes),
        polygon.evidence_ids,
    )


def _pairs(
    key: str,
    mark: str,
    levels: Sequence[CandidateLevel],
    max_slab_thickness_mm: int,
    thicknesses_mm: set[int],
) -> tuple[ElevationCandidate, ...]:
    """Передать резолверу только пары, согласованные с толщиной плиты."""
    if len(thicknesses_mm) > 1:
        return ()
    pairs: list[ElevationCandidate] = []
    for bottom, top in combinations(levels, 2):
        thickness = top.elevation_mm - bottom.elevation_mm
        if not 0 < thickness <= max_slab_thickness_mm:
            continue
        if thicknesses_mm and thickness not in thicknesses_mm:
            continue
        pairs.append(
            ElevationCandidate(
                id=f"{key}:{bottom.elevation_mm}:{top.elevation_mm}",
                mark=mark,
                bottom_mm=bottom.elevation_mm,
                top_mm=top.elevation_mm,
                thickness_mm=thickness,
                evidence_ids=merge_ids(bottom.evidence_ids, top.evidence_ids),
            )
        )
    return tuple(pairs)


@dataclass(frozen=True, slots=True)
class _SlabCandidates:
    scale_mm_per_pt: float
    prefix: str
    element_kind: str = "slab"
    max_slab_thickness_mm: int = 1500
    max_label_distance_pt: float | None = None

    def build_candidates(
        self, sheets: Sequence[ExtractedSheet]
    ) -> tuple[ElementCandidate, ...]:
        elements: list[ElementCandidate] = []
        occurrences: Counter[str] = Counter()
        for sheet in sheets:
            labels = tuple(slab_labels(sheet.evidences))
            levels: dict[str, list[CandidateLevel]] = defaultdict(list)
            for level in find_elevation_candidates(sheet.evidences):
                levels[normalize_mark(level.mark)].append(level)
            thicknesses: dict[str, dict[str, int]] = defaultdict(dict)
            for evidence in sheet.evidences:
                thickness = parse_slab_thickness_mm(evidence.source_text or "")
                if thickness is not None:
                    nearest = nearest_label(evidence_center(evidence), labels)
                    mark_key = normalize_mark(nearest[1]) if nearest else ""
                    thicknesses[mark_key][evidence.id] = thickness
            for index, polygon in enumerate(sheet.polygons, start=1):
                xs, ys = zip(*polygon.outer)
                x0, y0, x1, y1 = min(xs), min(ys), max(xs), max(ys)
                center = (x0 + x1) / 2, (y0 + y1) / 2
                limit = self.max_label_distance_pt
                if limit is None:
                    limit = max(x1 - x0, y1 - y0) * 1.5
                label = nearest_label(center, labels, max_distance_pt=limit)
                normalized = normalize_mark(label[1]) if label else ""
                suffix = normalized or f"{sheet.page}:{index}"
                base = f"{self.prefix}:{suffix}"
                # Повтор марки должен дойти до резолвера как конфликт двух элементов.
                occurrences[base] += 1
                count = occurrences[base]
                key = base if count == 1 else f"{base}:{count}"
                mark = label[1] if label else key
                matching = levels[normalized]
                explicit = thicknesses[normalized]
                pairs = _pairs(
                    key,
                    mark,
                    matching,
                    self.max_slab_thickness_mm,
                    set(explicit.values()),
                )
                ids = merge_ids(polygon.evidence_ids, explicit)
                if label:
                    ids = merge_ids(ids, (label[0].id,))
                if not pairs:
                    ids = merge_ids(ids, *(level.evidence_ids for level in matching))
                elements.append(
                    ElementCandidate(
                        element_key=key,
                        kind=self.element_kind,
                        mark=mark,
                        storey=None,
                        plan_polygon_mm=_scaled(
                            polygon, self.scale_mm_per_pt, sheet.height_pt
                        ),
                        elevation_candidates=pairs,
                        evidence_ids=ids,
                        resolution_source="auto_parsed",
                    )
                )
        return tuple(elements)


def run_pdf(
    pdf_path: Path,
    page_indices: Sequence[int],
    revision_id: str,
    resolver: ResolverAdapter,
    output_dir: Path,
    *,
    scale_mm_per_pt: float = 1.0,
    element_key_prefix: str = "slab",
    element_kind: str = "slab",
    project_key: str | None = None,
    max_slab_thickness_mm: int = 1500,
    max_label_distance_pt: float | None = None,
    view_definition: ViewDefinition = "ReferenceView_V1.2",
    build_id: str | None = None,
) -> PipelineOutput:
    """Построить плиты выбранных страниц. Индексы PDF отсчитываются с нуля."""
    if not isfinite(scale_mm_per_pt) or scale_mm_per_pt <= 0:
        raise ValueError("Масштаб должен быть положительным конечным числом")
    if max_slab_thickness_mm <= 0:
        raise ValueError("Максимальная толщина плиты должна быть положительной")
    if max_label_distance_pt is not None and (
        not isfinite(max_label_distance_pt) or max_label_distance_pt < 0
    ):
        raise ValueError("Расстояние до марки должно быть конечным и неотрицательным")
    if project_key is not None:
        if not project_key.strip():
            raise ValueError("Пустой ключ проекта")
        element_key_prefix = f"{project_key}:{element_key_prefix}"
    return CorePipeline(
        extractor=_PdfExtractor(pdf_path, page_indices, revision_id),
        candidate_builder=_SlabCandidates(
            scale_mm_per_pt=scale_mm_per_pt,
            prefix=element_key_prefix,
            element_kind=element_kind,
            max_slab_thickness_mm=max_slab_thickness_mm,
            max_label_distance_pt=max_label_distance_pt,
        ),
        resolver=resolver,
        writer=StepIfcWriter(output_dir, view_definition=view_definition),
        verifier=IfcOpenShellVerifier(),
    ).run(build_id=build_id)
