"""Сквозной конвейер: extract -> candidates -> resolve -> build -> verify -> quantities.

Ядро не знает, откуда берутся листы и чем пишется IFC: этапы подключаются протоколами.
"""

import hashlib
from collections import Counter
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from math import fsum
from pathlib import Path
from typing import Protocol

from .contracts import (
    BuildResult,
    ElementCandidate,
    ElevationCandidate,
    EvidenceRef,
    ExtractedSheet,
    Polygon2D,
    QuantityLine,
    ResolutionDecision,
    ResolvedElement,
    ReviewItem,
    VerificationReport,
    stable_global_id,
)
from .ifc_io import write_assumptions_draft_ifc
from .resolver import (
    CliResolverAdapter,
    ResolverAdapter,
    merge_ids,
    normalize_mark,
    validate_decision,
)


class SheetExtractor(Protocol):
    """Этап 1: векторная геометрия листов."""

    def extract(self) -> tuple[ExtractedSheet, ...]: ...


class CandidateBuilder(Protocol):
    """Этап 2: элементы плана и возможные отметки."""

    def build_candidates(
        self, sheets: Sequence[ExtractedSheet]
    ) -> tuple[ElementCandidate, ...]: ...


class IfcWriter(Protocol):
    """Этап 4: запись IFC; возвращает `(ifc_path, ifc_sha256)`."""

    def write(
        self, elements: Sequence[ResolvedElement], build_id: str
    ) -> tuple[str, str]: ...


class IfcVerifier(Protocol):
    """Этап 5: независимое чтение записанного файла."""

    def verify(
        self, ifc_path: str, ifc_sha256: str, elements: Sequence[ResolvedElement]
    ) -> VerificationReport: ...


@dataclass(frozen=True, slots=True)
class PipelineOutput:
    """Всё, что нужно для ведомости и её объяснения."""

    build: BuildResult
    verification: VerificationReport | None
    quantities: tuple[QuantityLine, ...]
    evidences: dict[str, EvidenceRef]


def _collect_evidences(sheets: Sequence[ExtractedSheet]) -> dict[str, EvidenceRef]:
    evidences: dict[str, EvidenceRef] = {}
    for sheet in sheets:
        for evidence in sheet.evidences:
            if evidences.setdefault(evidence.id, evidence) != evidence:
                raise ValueError("duplicate_evidence_id")
    return evidences


def _require_unique(elements: Sequence[ElementCandidate]) -> None:
    keys = {element.element_key for element in elements}
    global_ids = {stable_global_id(key) for key in keys}
    if len(keys) != len(elements) or len(global_ids) != len(elements):
        raise ValueError("duplicate_element_key")


def _sheet_reviews(
    sheets: Sequence[ExtractedSheet], candidates: Sequence[ElementCandidate]
) -> Iterator[ReviewItem]:
    referenced: set[str] = set()
    for candidate in candidates:
        referenced.update(candidate.evidence_ids)
        for elevation in candidate.elevation_candidates:
            referenced.update(elevation.evidence_ids)

    for sheet in sheets:
        key = f"sheet:{sheet.document_sha256[:12]}:{sheet.page}"
        if sheet.dropped_curves or sheet.raster_images:
            yield ReviewItem(
                element_key=f"{key}:media",
                status="error",
                reason=(
                    f"Пропущено кривых {sheet.dropped_curves}, "
                    f"растровых изображений {sheet.raster_images}"
                ),
                evidence_ids=(),
            )
        if not any(e.id in referenced for e in sheet.evidences):
            yield ReviewItem(
                element_key=key,
                status="missing",
                reason="Лист не учтён: не найдено кандидатов или связанных отметок",
                evidence_ids=(),
            )


def _count_marks(elements: Sequence[ElementCandidate]) -> dict[str, int]:
    """Число элементов на марку; варианты записи одной марки считаются вместе."""
    normalized = Counter(normalize_mark(element.mark) for element in elements)
    return {
        element.mark: normalized[normalize_mark(element.mark)] for element in elements
    }


def _default_build_id(
    sheets: Sequence[ExtractedSheet],
    resolved: Sequence[ResolvedElement],
    review_queue: Sequence[ReviewItem],
) -> str:
    """Одинаковый вход и решения дают одинаковый идентификатор сборки."""
    sources = [(s.document_sha256, s.revision_id, s.page) for s in sheets]
    content = repr((sources, list(resolved), list(review_queue)))
    return hashlib.sha256(content.encode("utf-8")).hexdigest()[:16]


def _ring_area(ring: Sequence[tuple[float, float]]) -> float:
    shifted = (*ring[1:], *ring[:1])
    pairs = zip(ring, shifted, strict=True)
    return abs(sum(x0 * y1 - x1 * y0 for (x0, y0), (x1, y1) in pairs)) / 2


def _net_area_m2(polygon: Polygon2D) -> float:
    holes = sum(_ring_area(hole) for hole in polygon.holes)
    return (_ring_area(polygon.outer) - holes) / 1_000_000


def _quantity_line(
    element: ResolvedElement, measured_m3: float | None, complete: bool
) -> QuantityLine:
    """Собрать строку; без замера по IFC объём расчётный и не подтверждён."""
    area_m2 = fsum(
        _net_area_m2(p) for p in (element.plan_polygon_mm, *element.extra_polygons)
    )
    height_m = (element.top_mm - element.bottom_mm) / 1000
    calculated_m3 = area_m2 * height_m
    product = f"{area_m2:.6f} м² × {height_m:.3f} м = {calculated_m3:.6f} м³"
    if measured_m3 is None:
        formula = f"расчёт по контуру без замера IFC: {product}"
    else:
        formula = f"замер тела IFC; контроль по контуру: {product}"
    return QuantityLine(
        line_id=f"net_volume:{element.element_key}",
        element_key=element.element_key,
        global_id=element.global_id,
        kind=element.kind,
        mark=element.mark,
        net_volume_m3=calculated_m3 if measured_m3 is None else measured_m3,
        formula=formula,
        verified=measured_m3 is not None,
        complete=complete,
        evidence_ids=element.evidence_ids,
    )


def _provenance_refusal(
    element: ElementCandidate, chosen: ElevationCandidate, decision: ResolutionDecision
) -> str | None:
    """Проверить, что решение не отменяет ограничения входного элемента."""
    if decision.reason.strip().upper() == "HOLD_DO_NOT_GUESS":
        return "HOLD_DO_NOT_GUESS"
    if (
        element.resolution_source == "skill_assumption"
        and decision.resolution_source not in (None, "skill_assumption")
    ):
        return "Решение скрывает допущение элемента"
    package = chosen.rule_package_sha256
    if package is not None and (
        decision.rule_package_sha256 not in (None, package)
        or any(ref.package_sha256 != package for ref in decision.assumptions)
    ):
        return "Пакет решения отличается от пакета кандидата"
    return None


@dataclass(frozen=True, slots=True)
class CorePipeline:
    """Строит только подтверждённое; остальное отдаёт человеку."""

    extractor: SheetExtractor
    candidate_builder: CandidateBuilder
    resolver: ResolverAdapter
    writer: IfcWriter
    verifier: IfcVerifier
    approved_packages: Mapping[str, str] | None = None
    has_current_stage_p_fact: bool = False
    assumptions_draft_path: Path | None = None

    def run(self, build_id: str | None = None) -> PipelineOutput:
        """Выполнить все этапы; без `build_id` он выводится из содержимого."""
        sheets = self.extractor.extract()
        evidences = _collect_evidences(sheets)
        candidates = self.candidate_builder.build_candidates(sheets)
        _require_unique(candidates)

        resolved, review_queue = self._resolve(candidates, evidences)
        review_queue += tuple(_sheet_reviews(sheets, candidates))
        if build_id is None:
            build_id = _default_build_id(sheets, resolved, review_queue)
        accepted = tuple(e for e in resolved if not e.has_skill_assumption)
        has_assumptions = len(accepted) != len(resolved)
        ifc_path: str | None = None
        ifc_sha256: str | None = None
        report: VerificationReport | None = None
        volumes: dict[str, float] = {}
        if accepted:
            ifc_path, ifc_sha256 = self.writer.write(accepted, build_id)
            report = self.verifier.verify(ifc_path, ifc_sha256, accepted)
            if report.ok and report.ifc_sha256 == ifc_sha256:
                volumes = report.measured_volumes_m3
            if any(e.global_id not in volumes for e in accepted):
                review_queue += (
                    ReviewItem(
                        "ifc:verification",
                        "error",
                        "Проверка IFC не подтвердила все объёмы",
                        (),
                    ),
                )
        elif not resolved and not review_queue:
            review_queue = (ReviewItem("input", "missing", "Нет входных листов", ()),)

        if has_assumptions and self.assumptions_draft_path is not None:
            write_assumptions_draft_ifc(
                resolved,
                self.assumptions_draft_path,
                accepted_path=Path(ifc_path) if ifc_path else None,
            )
        complete = not review_queue and not has_assumptions

        build = BuildResult(
            build_id=build_id,
            ifc_path=ifc_path,
            ifc_sha256=ifc_sha256,
            elements=resolved,
            review_queue=review_queue,
            complete=complete,
        )
        quantities = tuple(
            _quantity_line(element, volumes.get(element.global_id), complete)
            for element in accepted
        )
        return PipelineOutput(build, report, quantities, evidences)

    def _resolve(
        self,
        candidates: Sequence[ElementCandidate],
        evidences: dict[str, EvidenceRef],
    ) -> tuple[tuple[ResolvedElement, ...], tuple[ReviewItem, ...]]:
        mark_counts = _count_marks(candidates)
        resolved: list[ResolvedElement] = []
        review_queue: list[ReviewItem] = []
        external = isinstance(self.resolver, CliResolverAdapter)
        for element in candidates:
            answer = self.resolver.resolve(element, evidences, mark_counts)
            decision = validate_decision(
                answer,
                element,
                evidences,
                decision_origin="ai" if external else "deterministic",
                approved_packages=self.approved_packages,
                has_current_stage_p_fact=(
                    self.has_current_stage_p_fact
                    or element.resolution_source == "confirmed"
                    or element.parameter_sources.has_source("confirmed")
                ),
            )
            if decision.status != "resolved":
                review_queue.append(
                    ReviewItem(
                        element_key=element.element_key,
                        status=decision.status,
                        reason=decision.reason,
                        evidence_ids=decision.evidence_ids,
                        alternatives=decision.alternatives,
                    )
                )
                continue

            # validate_decision гарантирует ровно одного кандидата с таким ID.
            chosen_id = decision.chosen_candidate_id
            chosen = next(c for c in element.elevation_candidates if c.id == chosen_id)
            source = decision.resolution_source or element.resolution_source
            refusal = _provenance_refusal(element, chosen, decision)
            if refusal:
                review_queue.append(
                    ReviewItem(
                        element.element_key,
                        "error",
                        refusal,
                        element.evidence_ids,
                    )
                )
                continue
            resolved.append(
                ResolvedElement(
                    element_key=element.element_key,
                    global_id=stable_global_id(element.element_key),
                    kind=element.kind,
                    mark=element.mark,
                    storey=element.storey,
                    plan_polygon_mm=element.plan_polygon_mm,
                    extra_polygons=element.extra_polygons,
                    bottom_mm=chosen.bottom_mm,
                    top_mm=chosen.top_mm,
                    evidence_ids=merge_ids(
                        element.evidence_ids,
                        chosen.evidence_ids,
                        decision.evidence_ids,
                    ),
                    decision=decision,
                    resolution_source=source,
                    parameter_sources=element.parameter_sources,
                    assumptions=decision.assumptions,
                    rule_package_sha256=(
                        decision.rule_package_sha256 or chosen.rule_package_sha256
                    ),
                )
            )
        return tuple(resolved), tuple(review_queue)


def _verification_text(line: QuantityLine, output: PipelineOutput) -> str:
    report = output.verification
    if report is None:
        return "НЕ ПРОЙДЕНА - проверка IFC не выполнялась"
    if line.verified:
        return f"пройдена, IFC sha256 {report.ifc_sha256}"
    if not report.ok:
        issues = "; ".join(report.issues) or "причина не указана"
        return f"НЕ ПРОЙДЕНА - {issues}"
    if report.ifc_sha256 != output.build.ifc_sha256:
        return "НЕ ПРОЙДЕНА - проверен другой файл IFC"
    return "НЕ ПРОЙДЕНА - в IFC не измерен объём элемента"


def _completeness_text(line: QuantityLine, output: PipelineOutput) -> str:
    if line.complete:
        return "ведомость полная"
    if output.build.skill_assumption_count:
        return "ведомость НЕПОЛНАЯ - допущения скилла исключены из объёмов"
    pending = len(output.build.review_queue)
    if pending:
        return f"ведомость НЕПОЛНАЯ - элементов на ручном разборе: {pending}"
    return "ведомость НЕПОЛНАЯ - построенное не подтверждено проверкой IFC"


def _evidence_text(evidence_id: str, evidence: EvidenceRef | None) -> str:
    if evidence is None:
        return f"- {evidence_id}: источник не найден"
    bbox = ", ".join(f"{value:g}" for value in evidence.bbox_pt)
    text = "без текста" if evidence.source_text is None else f"«{evidence.source_text}»"
    return (
        f"- {evidence_id}: стр. {evidence.page}, bbox_pt ({bbox}), "
        f"{evidence.kind}, {text}, ревизия {evidence.revision_id}"
    )


def explain_quantity(line_id: str, output: PipelineOutput) -> str:
    """Объяснить строку ведомости по-русски: от числа до места в документе."""
    line = next((q for q in output.quantities if q.line_id == line_id), None)
    if line is None:
        raise ValueError(f"строка ведомости не найдена: {line_id}")
    key = line.element_key
    element = next((e for e in output.build.elements if e.element_key == key), None)
    if element is None:
        raise ValueError(f"элемент строки не найден: {key}")

    height_mm = element.top_mm - element.bottom_mm
    storey = element.storey or "не указан"
    return "\n".join(
        [
            f"Строка ведомости: {line.line_id}",
            f"Элемент: {key} / GlobalId {line.global_id}",
            f"Тип: {line.kind}, марка {line.mark}, этаж: {storey}",
            f"Отметки: {element.bottom_mm}..{element.top_mm} мм, высота {height_mm} мм",
            f"Выбор отметок: {element.decision.reason}",
            f"Объём: {line.net_volume_m3:.6f} м³ ({line.formula})",
            f"Проверка: {_verification_text(line, output)}",
            f"Полнота: {_completeness_text(line, output)}",
            "Источники:",
            *(_evidence_text(i, output.evidences.get(i)) for i in line.evidence_ids),
        ]
    )
