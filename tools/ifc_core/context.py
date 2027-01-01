"""Готовый контекст листа (виды, масштаб, оси, маски плит) как вход конвейера.

Контекст поставляет внешний `ContextProvider`; ядро не знает, откуда он взят.
Тело строится только по подтверждённым данным, остальное уходит на ручной разбор.
"""

from collections.abc import Iterator, Sequence
from dataclasses import KW_ONLY, dataclass
from typing import Final, Literal, Protocol

from .contracts import (
    ElementCandidate,
    ElevationCandidate,
    EvidenceRef,
    ExtractedSheet,
    Polygon2D,
    ResolutionSource,
    _require_finite,
    _require_page,
    make_element_key,
)
from .ifc_io import Ring
from .resolver import WHOLE_SHEET_FALLBACK_KIND, merge_ids

# Так поставщик контекста помечает источник, который человек не подтверждал.
_AUTO_PARSED_PREFIX: Final = "auto_parsed:"


def _require_text(name: str, value: str) -> None:
    if not value.strip():
        raise ValueError(f"{name}: пустая строка")


@dataclass(frozen=True, slots=True)
class SheetIssue:
    """Препятствие, из-за которого листу или виду нельзя доверять полностью."""

    code: str
    page: int
    reason: str
    evidence_ids: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        _require_text("code", self.code)
        _require_text("reason", self.reason)
        _require_page(self.page)


@dataclass(frozen=True, slots=True)
class ScaleEvidence:
    """Масштаб вида и его источник."""

    mm_per_pt: float
    source: str
    confirmed: bool
    evidence_ids: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        _require_finite("mm_per_pt", self.mm_per_pt)
        if self.mm_per_pt <= 0:
            raise ValueError("mm_per_pt: масштаб должен быть положительным")


@dataclass(frozen=True, slots=True)
class GridAxis:
    """Координационная ось вида."""

    label: str
    family: Literal["x", "y"]
    coord_mm: float
    evidence_ids: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        _require_text("label", self.label)
        _require_finite("coord_mm", self.coord_mm)


@dataclass(frozen=True, slots=True)
class SlabRegionMask:
    """Контур плиты в мм; неизвестные отметка и толщина остаются `None`.

    `confirmed` разрешает построение, `source` говорит, кто определил данные:
    человек или однозначный автоматический разбор.
    """

    mask_id: str
    kind: Literal["floor_slab", "foundation_slab"]
    mark: str
    outer_mm: Ring
    holes_mm: tuple[Ring, ...] = ()
    extra_profiles_mm: tuple[tuple[Ring, tuple[Ring, ...]], ...] = ()
    top_mm: int | None = None
    thickness_mm: int | None = None
    confirmed: bool = False
    issue_reason: str | None = None
    evidence_ids: tuple[str, ...] = ()
    source: Literal["confirmed", "auto_parsed"] = "confirmed"

    def __post_init__(self) -> None:
        profiles = ((self.outer_mm, self.holes_mm), *self.extra_profiles_mm)
        for outer, holes in profiles:
            for ring in (outer, *holes):
                if len(ring) < 3:
                    raise ValueError("ring: в контуре должно быть не менее 3 точек")
                for x, y in ring:
                    _require_finite("ring", x, y)
        if self.top_mm is not None:
            _require_finite("top_mm", self.top_mm)
        if self.thickness_mm is not None:
            _require_finite("thickness_mm", self.thickness_mm)
            if self.thickness_mm <= 0:
                raise ValueError("thickness_mm: толщина должна быть положительной")


@dataclass(frozen=True, slots=True)
class ViewRegion:
    """Один вид листа со своим масштабом, осями и плитами."""

    view_key: str
    page: int
    title: str | None
    storey: str | None
    scale: ScaleEvidence | None
    axes: tuple[GridAxis, ...] = ()
    slabs: tuple[SlabRegionMask, ...] = ()
    issues: tuple[SheetIssue, ...] = ()

    def __post_init__(self) -> None:
        _require_text("view_key", self.view_key)
        _require_page(self.page)


@dataclass(frozen=True, slots=True)
class SheetContext:
    """Всё, что поставщик знает об одной странице документа."""

    document_sha256: str
    revision_id: str
    page: int
    width_pt: float
    height_pt: float
    views: tuple[ViewRegion, ...] = ()
    issues: tuple[SheetIssue, ...] = ()
    evidences: tuple[EvidenceRef, ...] = ()

    def __post_init__(self) -> None:
        _require_page(self.page)
        _require_finite("sheet", self.width_pt, self.height_pt)
        if self.width_pt <= 0 or self.height_pt <= 0:
            raise ValueError("sheet: размеры страницы должны быть положительными")


class ContextProvider(Protocol):
    """Источник контекстов: портал, файл или тестовая заглушка."""

    def load_contexts(self, revision_id: str) -> tuple[SheetContext, ...]: ...


def _fallback_id(ctx: SheetContext, scope: str, name: str) -> str:
    return f"ctx:{ctx.document_sha256[:12]}:{ctx.page}:{scope}:{name}"


def _view_scope(view: ViewRegion) -> str:
    return f"view:{view.view_key}"


def _slab_evidence_ids(
    ctx: SheetContext, view: ViewRegion, slab: SlabRegionMask
) -> tuple[str, ...]:
    """Источники плиты; без них - один постоянный ID, общий для обоих адаптеров."""
    fallback = _fallback_id(ctx, _view_scope(view), f"slab:{slab.mask_id}")
    return merge_ids(slab.evidence_ids) or (fallback,)


def _slab_source(slab: SlabRegionMask, ev_ids: tuple[str, ...]) -> ResolutionSource:
    """`confirmed` - только если это не опровергают ни маска, ни её источники."""
    if slab.source != "confirmed":
        return slab.source
    if slab.confirmed is not True:
        return "auto_parsed"
    if any(evidence_id.startswith(_AUTO_PARSED_PREFIX) for evidence_id in ev_ids):
        return "auto_parsed"
    return "confirmed"


def _issue_texts(
    ctx: SheetContext, scope: str, issues: Sequence[SheetIssue]
) -> dict[str, str]:
    """ID источников замечаний и текст первого замечания для каждого."""
    texts: dict[str, str] = {}
    for index, issue in enumerate(issues, start=1):
        fallback = _fallback_id(ctx, scope, f"issue:{index}")
        for evidence_id in issue.evidence_ids or (fallback,):
            texts.setdefault(evidence_id, f"{issue.code}: {issue.reason}")
    return texts


def _referenced_evidences(ctx: SheetContext) -> Iterator[EvidenceRef]:
    """Запись размером с лист для каждого ID, на который ссылается контекст.

    Это диагностика для ручного разбора: `validate_decision` не примет по ней решение.
    """

    def whole_sheet(evidence_id: str, kind: str, text: str | None) -> EvidenceRef:
        return EvidenceRef(
            id=evidence_id,
            document_sha256=ctx.document_sha256,
            revision_id=ctx.revision_id,
            page=ctx.page,
            bbox_pt=(0.0, 0.0, ctx.width_pt, ctx.height_pt),
            kind=kind,
            source_text=text,
        )

    for evidence_id, text in _issue_texts(ctx, "sheet", ctx.issues).items():
        yield whole_sheet(evidence_id, "context_issue", text)
    for view in ctx.views:
        texts = _issue_texts(ctx, _view_scope(view), view.issues)
        for evidence_id, text in texts.items():
            yield whole_sheet(evidence_id, "context_issue", text)
        for slab in view.slabs:
            for evidence_id in _slab_evidence_ids(ctx, view, slab):
                yield whole_sheet(
                    evidence_id, WHOLE_SHEET_FALLBACK_KIND, slab.issue_reason
                )


@dataclass(frozen=True, slots=True)
class ContextSheetExtractor:
    """Этап 1: листы и источники из контекста, без чтения PDF."""

    provider: ContextProvider
    revision_id: str

    def extract(self) -> tuple[ExtractedSheet, ...]:
        contexts = self.provider.load_contexts(self.revision_id)
        # Источник может лежать на другом листе (план ссылается на разрез):
        # второй EvidenceRef с тем же ID конвейер отверг бы.
        known = {evidence.id for ctx in contexts for evidence in ctx.evidences}
        sheets: list[ExtractedSheet] = []
        for ctx in contexts:
            evidences = list(ctx.evidences)
            for evidence in _referenced_evidences(ctx):
                if evidence.id not in known:
                    known.add(evidence.id)
                    evidences.append(evidence)
            codes = {issue.code for issue in ctx.issues}
            codes.update(issue.code for view in ctx.views for issue in view.issues)
            sheets.append(
                ExtractedSheet(
                    document_sha256=ctx.document_sha256,
                    revision_id=ctx.revision_id,
                    page=ctx.page,
                    width_pt=ctx.width_pt,
                    height_pt=ctx.height_pt,
                    segments=(),
                    polygons=(),
                    evidences=tuple(evidences),
                    dropped_curves=int("curves_dropped" in codes),
                    raster_images=int("raster_only" in codes),
                )
            )
        return tuple(sheets)


@dataclass(frozen=True, slots=True)
class ContextCandidateBuilder:
    """Этап 2: плиты контекста; отметки - только у полностью подтверждённых."""

    provider: ContextProvider
    revision_id: str
    _: KW_ONLY
    project_key: str
    building_key: str = "B1"
    max_slab_thickness_mm: int = 1500

    def __post_init__(self) -> None:
        if self.max_slab_thickness_mm <= 0:
            raise ValueError("max_slab_thickness_mm: требуется положительное число")

    def build_candidates(
        self, sheets: Sequence[ExtractedSheet]
    ) -> tuple[ElementCandidate, ...]:
        known = {evidence.id for sheet in sheets for evidence in sheet.evidences}
        used_keys: set[str] = set()
        elements: list[ElementCandidate] = []
        for ctx in self.provider.load_contexts(self.revision_id):
            count_before = len(elements)
            for view in ctx.views:
                elements.extend(
                    self._slab(ctx, view, slab, known, used_keys) for slab in view.slabs
                )
                if view.issues and not view.slabs:
                    texts = _issue_texts(ctx, _view_scope(view), view.issues)
                    storey = _storey_name(view)
                    name = view.view_key
                    elements.append(
                        self._issue(view.page, storey, name, tuple(texts), used_keys)
                    )
            if ctx.issues and len(elements) == count_before:
                texts = _issue_texts(ctx, "sheet", ctx.issues)
                name = f"sheet-{ctx.page}"
                elements.append(
                    self._issue(ctx.page, None, name, tuple(texts), used_keys)
                )
        return tuple(elements)

    def _slab(
        self,
        ctx: SheetContext,
        view: ViewRegion,
        slab: SlabRegionMask,
        known: set[str],
        used_keys: set[str],
    ) -> ElementCandidate:
        storey = _storey_name(view)
        name = f"{view.view_key}:{slab.mark}"
        key = self._unique_key(storey, view.page, slab.kind, name, used_keys)
        ev_ids = _slab_evidence_ids(ctx, view, slab)
        trusted = (
            not ctx.issues
            and not view.issues
            and view.scale is not None
            and view.scale.confirmed is True
            and known.issuperset(ev_ids)
        )
        elevations = self._elevations(slab, key, ev_ids) if trusted else ()
        return ElementCandidate(
            element_key=key,
            kind=slab.kind,
            mark=slab.mark,
            storey=storey,
            plan_polygon_mm=Polygon2D(slab.outer_mm, slab.holes_mm, ev_ids),
            elevation_candidates=elevations,
            evidence_ids=ev_ids,
            extra_polygons=tuple(
                Polygon2D(outer, holes, ev_ids)
                for outer, holes in slab.extra_profiles_mm
            ),
            resolution_source=_slab_source(slab, ev_ids),
        )

    def _elevations(
        self, slab: SlabRegionMask, key: str, ev_ids: tuple[str, ...]
    ) -> tuple[ElevationCandidate, ...]:
        top, thickness = slab.top_mm, slab.thickness_mm
        if slab.confirmed is not True or slab.issue_reason:
            return ()
        if top is None or thickness is None:
            return ()
        if not 0 < thickness <= self.max_slab_thickness_mm:
            return ()
        return (
            ElevationCandidate(
                id=f"{key}:ctx",
                mark=slab.mark,
                bottom_mm=top - thickness,
                top_mm=top,
                thickness_mm=thickness,
                evidence_ids=ev_ids,
            ),
        )

    def _issue(
        self,
        page: int,
        storey: str | None,
        name: str,
        ev_ids: tuple[str, ...],
        used_keys: set[str],
    ) -> ElementCandidate:
        """Замечание без плит: без отметок не строится, но держит `complete=False`.

        Иначе вид с замечанием потерялся бы рядом с построенным видом того же листа.
        """
        kind = "context_issue"
        return ElementCandidate(
            element_key=self._unique_key(storey, page, kind, name, used_keys),
            kind=kind,
            mark=f"{kind}:{name}",
            storey=storey,
            plan_polygon_mm=Polygon2D((), (), ev_ids),
            elevation_candidates=(),
            evidence_ids=ev_ids,
            resolution_source="auto_parsed",
        )

    def _unique_key(
        self, storey: str | None, page: int, kind: str, name: str, used_keys: set[str]
    ) -> str:
        base = make_element_key(
            self.project_key, self.building_key, storey or f"page-{page}", kind, name
        )
        key, number = base, 1
        while key in used_keys:
            number += 1
            key = f"{base}:{number}"
        used_keys.add(key)
        return key


def _storey_name(view: ViewRegion) -> str | None:
    return view.storey if view.storey and view.storey.strip() else None
