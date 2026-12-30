"""Локальная сборка IFC по маскам монолита. В JSON выходят только сводные метрики."""

from __future__ import annotations

import json
import re
from collections import Counter
from dataclasses import asdict, dataclass
from pathlib import Path
from time import perf_counter
from typing import get_args

from tools.ifc_core import (
    ContextCandidateBuilder,
    ContextSheetExtractor,
    CorePipeline,
    DeterministicResolver,
    IfcOpenShellVerifier,
    ResolverAdapter,
    ReviewStatus,
)
from tools.ifc_core.moscow_profile import check_moscow_ifc
from tools.ifc_core.report import _facts, _section, render_engineer_report

from .contracts import SectionContext
from .monolith_context import AUTO_PARSED_PREFIX, MonolithPagesContextProvider


def _check_alias(alias: str) -> None:
    if (
        not re.fullmatch(r"[\w-]+", alias)
        or re.fullmatch(r"[0-3][a-zA-Z0-9_$]{21}", alias)
        or re.fullmatch(r"[a-fA-F0-9]{32}", alias.replace("-", ""))
    ):
        raise ValueError("invalid_alias")


@dataclass(frozen=True, slots=True)
class MonolithPilotReport:
    alias: str
    pages_total: int
    views_total: int
    slabs_total: int
    resolved_count: int
    review_queue_count: int
    review_statuses: dict[str, int]
    complete: bool
    verification_ok: bool | None
    moscow_content_verified: bool | None
    disallowed_entities: tuple[str, ...]
    schema_issues_count: int
    total_volume_m3: float
    elapsed_s: float
    confirmed_plates: int = 0
    auto_parsed_plates: int = 0
    true_review_items: int = 0

    def to_json(self) -> str:
        _check_alias(self.alias)
        if any(status not in get_args(ReviewStatus) for status in self.review_statuses):
            raise ValueError("invalid_review_status")
        if any(
            not re.fullmatch(r"IFC[A-Z0-9_]+", name)
            for name in self.disallowed_entities
        ):
            raise ValueError("invalid_entity_name")
        return json.dumps(asdict(self), allow_nan=False, sort_keys=True)


def run_monolith_pilot(
    monolith_json_path: Path,
    out_dir: Path,
    *,
    alias: str = "mono-1",
    resolver: ResolverAdapter | None = None,
    write_html_report: bool = True,
    allow_unconfirmed_clear: bool = True,
) -> MonolithPilotReport:
    """Проверить построенные тела. Подробный отчёт инженера остаётся локальным."""
    from .jk_runner import _ModelWriter

    started = perf_counter()
    _check_alias(alias)
    provider = MonolithPagesContextProvider.from_path(
        monolith_json_path, allow_unconfirmed_clear=allow_unconfirmed_clear
    )
    contexts = provider.load_contexts(alias)
    ctx = SectionContext(alias, alias)
    output = CorePipeline(
        extractor=ContextSheetExtractor(provider, alias),
        candidate_builder=ContextCandidateBuilder(
            provider, alias, project_key=alias, building_key=ctx.building_key
        ),
        resolver=DeterministicResolver() if resolver is None else resolver,
        writer=_ModelWriter(out_dir, ctx, monolith_json_path),
        verifier=IfcOpenShellVerifier(),
    ).run(alias)
    build = output.build
    # Считаем построенные плиты по их собственным источникам, без ссылок резолвера.
    auto_parsed = sum(
        any(e.startswith(AUTO_PARSED_PREFIX) for e in el.plan_polygon_mm.evidence_ids)
        for el in build.elements
    )
    confirmed = len(build.elements) - auto_parsed
    review_items = len(build.review_queue)
    verification = output.verification
    moscow = (
        check_moscow_ifc(Path(build.ifc_path), expected_sha256=build.ifc_sha256)
        if build.ifc_path
        else None
    )
    if write_html_report:
        path = out_dir / f"{alias}_report.html"
        if path.exists() and path.samefile(monolith_json_path):
            raise ValueError("output_overwrites_source")
        out_dir.mkdir(parents=True, exist_ok=True)
        summary = _section(
            "Плиты",
            _facts(
                (
                    ("Принято автоматически", str(auto_parsed)),
                    ("Подтверждено человеком", str(confirmed)),
                    ("Вопросов инженеру", str(review_items)),
                )
            ),
        )
        html = render_engineer_report(output, moscow=moscow)
        path.write_text(html.replace("</h1>", f"</h1>\n{summary}", 1), encoding="utf-8")

    return MonolithPilotReport(
        alias=alias,
        pages_total=len(contexts),
        views_total=provider.views_total,
        slabs_total=provider.slabs_total,
        resolved_count=len(build.elements),
        review_queue_count=review_items,
        confirmed_plates=confirmed,
        auto_parsed_plates=auto_parsed,
        true_review_items=review_items,
        review_statuses=dict(Counter(item.status for item in build.review_queue)),
        complete=build.complete and moscow is not None and moscow.content_verified,
        verification_ok=verification.ok if verification else None,
        moscow_content_verified=moscow.content_verified if moscow else None,
        disallowed_entities=moscow.disallowed_entities if moscow else (),
        schema_issues_count=len(moscow.schema_issues) if moscow else 0,
        total_volume_m3=(
            sum(verification.measured_volumes_m3.values(), 0.0) if verification else 0.0
        ),
        elapsed_s=perf_counter() - started,
    )
