"""Парный пилот на двух ревизиях. В отчёт попадают только числа, флаги и хеши."""

from __future__ import annotations

import json
import math
import sys
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass, replace
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

from tools.ifc_core.contracts import ElementCandidate, ExtractedSheet
from tools.ifc_core.ifc_io import StepIfcWriter
from tools.ifc_core.moscow_profile import check_moscow_ifc
from tools.ifc_core.pipeline import CorePipeline, IfcVerifier
from tools.ifc_core.resolver import (
    CliResolverAdapter,
    DeterministicResolver,
    ResolverAdapter,
    normalize_mark,
)


@dataclass(frozen=True, slots=True)
class PilotCase:
    """Одна ревизия. Эталон по element_key задаётся независимо от резолвера.

    Если B собирали отдельно, его кандидаты проходят сверку до первого вызова A.
    После сверки оба режима получают один и тот же порядок элементов и отметок.
    """

    sheets: tuple[ExtractedSheet, ...]
    candidates: tuple[ElementCandidate, ...]
    expected_volumes_m3: Mapping[str, float]
    candidates_b: tuple[ElementCandidate, ...] | None = None

    def extract(self) -> tuple[ExtractedSheet, ...]:
        return self.sheets

    def build_candidates(
        self, sheets: Sequence[ExtractedSheet]
    ) -> tuple[ElementCandidate, ...]:
        return self.candidates


@dataclass(frozen=True, slots=True)
class ModeMetrics:
    """pdf_coverage — доля элементов эталона, найденных на PDF до выбора отметок.

    body_completeness — доля эталона с проверенным телом IFC.
    Ошибка объёма — сумма абсолютных отклонений относительно суммы эталона.
    Без замера или без неизменных элементов соответствующая метрика равна null.
    """

    pdf_coverage: float
    body_completeness: float
    false_bodies: int
    volume_err_pct: float | None
    moscow_rv12_pass: bool
    global_id_stability: float | None
    sec_per_sheet: float
    review_items_count: int
    complete: bool


@dataclass(frozen=True, slots=True)
class PilotSummary:
    mode_a: ModeMetrics
    mode_b: ModeMetrics
    candidate_sha256: tuple[str, str]

    def to_json(self) -> str:
        return json.dumps(asdict(self), allow_nan=False, sort_keys=True)


def _digest(candidates: tuple[ElementCandidate, ...]) -> str:
    rows = []
    for item in sorted(candidates, key=lambda c: c.element_key):
        row = asdict(item)
        row["mark"] = normalize_mark(item.mark)
        row["elevation_candidates"] = [
            asdict(replace(c, mark=normalize_mark(c.mark)))
            for c in sorted(item.elevation_candidates, key=lambda c: c.id)
        ]
        rows.append(row)
    raw = json.dumps(rows, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return sha256(raw.encode()).hexdigest()


def _check_inputs(case: PilotCase) -> str:
    volumes = case.expected_volumes_m3
    if (
        not case.sheets
        or not volumes
        or any(not math.isfinite(v) or v <= 0 for v in volumes.values())
    ):
        raise ValueError("invalid_pilot_reference")
    digest = _digest(case.candidates)
    other = case.candidates if case.candidates_b is None else case.candidates_b
    if _digest(other) != digest:
        raise ValueError("candidate_sha256_mismatch")
    return digest


def _unchanged(rev1: PilotCase, rev2: PilotCase) -> set[str]:
    # Ссылки на листы и ID пар отметок могут меняться вместе с ревизией.
    def signatures(case: PilotCase) -> dict[str, tuple[object, ...]]:
        return {
            e.element_key: (
                case.expected_volumes_m3[e.element_key],
                e.kind,
                e.storey,
                normalize_mark(e.mark),
                e.plan_polygon_mm.outer,
                e.plan_polygon_mm.holes,
                sorted(
                    (normalize_mark(c.mark), c.bottom_mm, c.top_mm)
                    for c in e.elevation_candidates
                ),
            )
            for e in case.candidates
            if e.element_key in case.expected_volumes_m3
        }

    first, second = signatures(rev1), signatures(rev2)
    return {key for key in first.keys() & second.keys() if first[key] == second[key]}


def _run_mode(
    cases: tuple[PilotCase, PilotCase],
    unchanged: set[str],
    resolver: ResolverAdapter,
    verifier: IfcVerifier,
    writer: StepIfcWriter,
) -> ModeMetrics:
    total = covered = built = extra = reviews = 0
    deviation = reference = 0.0
    rv12 = complete = measured = True
    ids: list[dict[str, str]] = []
    started = perf_counter()
    for index, case in enumerate(cases, 1):
        result = CorePipeline(case, case, resolver, writer, verifier).run(f"rev{index}")
        build = result.build
        expected = case.expected_volumes_m3
        total += len(expected)
        covered += len(expected.keys() & {c.element_key for c in case.candidates})
        extra += sum(e.element_key not in expected for e in build.elements)
        reviews += len(build.review_queue)
        complete &= build.complete
        if build.ifc_path and build.ifc_sha256:
            rv12 &= check_moscow_ifc(
                Path(build.ifc_path), expected_sha256=build.ifc_sha256
            ).content_verified
        else:
            rv12 = False

        # При ошибке верификации ядро возвращает расчёт по контуру. Это не замер.
        actual = {
            q.element_key: q.net_volume_m3 for q in result.quantities if q.verified
        }
        measured &= bool(actual) and len(actual) == len(build.elements)
        ids.append(
            {q.element_key: q.global_id for q in result.quantities if q.verified}
        )
        built += len(expected.keys() & actual.keys())
        reference += sum(expected.values())
        deviation += sum(
            abs(expected.get(key, 0.0) - actual.get(key, 0.0))
            for key in expected.keys() | actual.keys()
        )
    stable = sum(key in ids[0] and ids[0][key] == ids[1].get(key) for key in unchanged)
    return ModeMetrics(
        pdf_coverage=covered / total,
        body_completeness=built / total,
        false_bodies=extra,
        volume_err_pct=round(100 * deviation / reference, 10) if measured else None,
        moscow_rv12_pass=rv12,
        global_id_stability=stable / len(unchanged) if unchanged else None,
        sec_per_sheet=(perf_counter() - started) / sum(len(c.sheets) for c in cases),
        review_items_count=reviews,
        complete=complete and rv12 and built == total and extra == 0,
    )


def run_ab_pilot(
    rev1: PilotCase,
    rev2: PilotCase,
    *,
    resolver_b: CliResolverAdapter | None = None,
    verifier: IfcVerifier | None = None,
) -> PilotSummary:
    """Построить и проверить обе ревизии в каждом режиме. По умолчанию B — stub."""
    digests = (_check_inputs(rev1), _check_inputs(rev2))
    unchanged = _unchanged(rev1, rev2)
    if verifier is None:
        from tools.ifc_core.ifc_io import IfcOpenShellVerifier

        verifier = IfcOpenShellVerifier()
    if resolver_b is None:
        resolver_b = CliResolverAdapter(
            (sys.executable, "-m", "tools.ifc_bridge.resolver_cli")
        )
    with TemporaryDirectory() as root:
        cases = (rev1, rev2)
        mode_a = _run_mode(
            cases,
            unchanged,
            DeterministicResolver(),
            verifier,
            StepIfcWriter(Path(root) / "a"),
        )
        mode_b = _run_mode(
            cases, unchanged, resolver_b, verifier, StepIfcWriter(Path(root) / "b")
        )
    return PilotSummary(mode_a, mode_b, digests)
