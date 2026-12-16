"""Автосборка без БД и сети: python -m app.cad_worker.site_benchmark CASE... --out DIR."""

from __future__ import annotations

import argparse
import hashlib
import json
import time
import tracemalloc
from collections import Counter, defaultdict
from pathlib import Path
from statistics import median
from typing import Annotated, Literal
from uuid import NAMESPACE_URL, uuid5

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from app.cad_worker import site_details, site_pairs
from app.cad_worker.site_benchmark_score import Snapshot, Truth, automatic, ratio, score
from app.contracts.cad_monolith import MonolithPagesFile
from app.contracts.cad_slab_preview import CadMaskSiteRead, CadSlabFloorRead
from app.services import (
    cad_floor_text,
    cad_mask_import,
    cad_mask_site,
    cad_monolith_estimates,
    cad_site_auto,
    cad_slab_preview,
)


class SectionCut(BaseModel):
    """Привязка самого чертежа разреза; совмещение проверяется в CAD по масштабу Z."""

    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    grid: str = Field(min_length=1, max_length=64)
    line_m: tuple[tuple[float, float], tuple[float, float]]
    view_direction: tuple[float, float]
    x_pt: tuple[float, float]


class Case(BaseModel):
    """Манифест локального контрольного среза. Эталон не передаётся сборщику."""

    model_config = ConfigDict(extra="forbid")
    pdf: cad_slab_preview.Digest
    masks: cad_slab_preview.Digest
    blocks: list[cad_floor_text.Block] = Field(default_factory=list, max_length=4096)
    cuts: dict[Annotated[int, Field(gt=0)], SectionCut] = Field(default_factory=dict)
    truth: list[tuple[str, cad_slab_preview.ViewKey, int, int]] | None = None

    def fingerprint(self) -> str:
        excluded = {"truth"} if self.cuts else {"truth", "cuts"}
        raw = self.model_dump_json(exclude=excluded).encode()
        return hashlib.sha256(raw).hexdigest()


class Comparison(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    versions: dict[
        Annotated[str, Field(pattern=r"^(baseline|candidate|supplier-[a-z0-9-]+)$")],
        Annotated[str, Field(min_length=1)],
    ]
    phase: Literal["raw", "budget", "final"]
    budget_minutes: float | None = Field(default=None, gt=0)
    minimum: float = Field(default=1, gt=0, le=1)


class _Source(BaseModel):
    pdf_sha256: cad_slab_preview.Digest
    pages: list[int]


class _Auto(MonolithPagesFile):
    source: _Source


def _read(path: Path) -> bytes:
    with path.open("rb") as stream:
        raw = stream.read(cad_mask_import.MAX_BYTES + 1)
    if len(raw) > cad_mask_import.MAX_BYTES:
        raise ValueError("Превышен размер файла")
    return raw


def _truth(root: Path) -> Truth | None:
    path = root / "truth.json"
    return Truth.model_validate_json(_read(path)) if path.exists() else None


def _load(root: Path) -> tuple[Case, MonolithPagesFile, str | None]:
    case = Case.model_validate_json(_read(root / "case.json"))
    raw = _read(root / "masks.json")
    if hashlib.sha256(raw).hexdigest() != case.masks:
        raise ValueError("Изменился срез масок")
    adapter: TypeAdapter[cad_mask_import.MaskSet | _Auto] = TypeAdapter(
        cad_mask_import.MaskSet | _Auto
    )
    data = adapter.validate_json(raw)
    if isinstance(data, cad_mask_import.MaskSet):
        if data.pdf != case.pdf or data.slabs is not None:
            raise ValueError("Требуется линейный срез того же PDF без готовой схемы")
        return case, data.document, data.snapshot
    if data.source.pdf_sha256 != case.pdf or sorted(data.source.pages) != sorted(
        p.page for p in data.pages
    ):
        raise ValueError("PDF или состав листов изменён")
    return case, data, None


def _score(case: Case, scenes: dict[str, CadMaskSiteRead]) -> dict[str, int] | None:
    if case.truth is None:
        return None
    actual = Counter(
        (grid, level.slab_view, level.top_mm, level.thickness_mm)
        for grid, scene in scenes.items()
        for level in scene.levels
    )
    expected: Counter[tuple[str, str, int, int | None]] = Counter(case.truth)
    return {
        "matched": sum((actual & expected).values()),
        "missed": sum((expected - actual).values()),
        "extra": sum((actual - expected).values()),
    }


def _recovery(
    document: MonolithPagesFile,
    case: Case,
    draft: cad_site_auto.Draft,
    cache: cad_site_auto.ProjectionCache,
) -> dict[str, object]:
    """Резервные виды для локальной сверки. Не изменяют паспорт и базовую сцену."""
    offered: dict[str, object] = {}
    for page in document.pages:
        n = page.page
        if n not in draft.excluded or page.status != "ok" or page.sheet.kind != "combined":
            continue
        _, review, _ = cad_monolith_estimates._grid_plan(page)
        if len(review) != 1:
            continue
        row = review[0]
        grid, floor = row.grid, row.floor
        plan = draft.passport.plans[n]
        if (
            grid is None
            or grid not in draft.scenes
            or floor is None
            or floor < 1
            or row.level_source != "plan"
            or plan.grids != [grid]
            or plan.floors != [floor]
            or plan.issues
            or plan.special
            or not plan.stamps
            or any(e.details.get("view") != row.view for e in page.elements)
        ):
            continue
        info = draft.passport.grids[grid]
        if info.plans[floor] != [n] or floor not in info.missing:
            continue
        scene = draft.scenes[grid]
        others = sorted(info.built, key=lambda f: (abs(f - floor), f))
        neighbors = list(dict.fromkeys(info.built[f] for f in others))[:2]
        if len(neighbors) < 2 or floor + 1 not in info.built:
            continue
        reference = cache.views[scene.reference].axes
        local = cad_site_auto.ProjectionCache()
        try:
            view, axes = local.project(page, row.view, reference)
            frame = local.views[row.view].frame
            errors = {}
            for ref in neighbors:
                other = cache.views[ref]
                cad_mask_site._align(axes, other.axes)
                # После переноса к общей опоре не подгоняем виды друг к другу.
                errors[ref] = max(
                    abs(a[key] + dx - b[key] - dy)
                    for a, b, dx, dy in zip(
                        axes, other.axes, frame.offset_mm, other.frame.offset_mm, strict=True
                    )
                    for key in a.keys() & b.keys()
                )
        except ValueError:
            continue
        if max(errors.values()) > 25 or not view.verticals_m:
            continue
        level = CadSlabFloorRead(
            grid=grid,
            floor=floor,
            view=row.view,
            level_source="plan",
            section_page=None,
            top_mm=row.top_mm,
            thickness_mm=row.thickness_mm,
            holes=row.holes,
            area_m2=row.area_m2,
            volume_m3=row.volume_m3,
            vertical_top_mm=None,
        )
        facts = cad_floor_text.extract(case.blocks, level, None)
        offered[str(n)] = {
            "grid": grid,
            "floor": floor,
            "view": row.view,
            "top_mm": row.top_mm,
            "thickness_mm": row.thickness_mm,
            "geometry": view.model_dump(mode="json"),
            "frame": {
                "size_pt": frame.size_pt,
                "offset_mm": frame.offset_mm,
                "mm_per_pt": frame.mm_per_pt,
                "rotation": page.diagnostics.rotation,
            },
            "neighbor_errors_mm": errors,
            "reference": scene.reference,
            "facts": [item.model_dump(mode="json") for item in facts],
        }
    return offered


def benchmark(root: Path, out: Path) -> dict[str, object]:
    start = time.perf_counter()
    case, document, snapshot = _load(root)
    revision = uuid5(NAMESPACE_URL, case.pdf)
    job = uuid5(revision, case.masks)
    cache = cad_site_auto.ProjectionCache()

    def run() -> cad_site_auto.Draft:
        return cad_site_auto.build(
            document,
            revision,
            job,
            case.masks,
            snapshot=snapshot,
            blocks=case.blocks,
            cache=cache,
        )

    ready = time.perf_counter()
    draft = run()
    cold = time.perf_counter()
    repeat = run()
    warm = time.perf_counter()
    if (
        draft.scenes != repeat.scenes
        or draft.passport != repeat.passport
        or draft.excluded != repeat.excluded
        or draft.text_checked != repeat.text_checked
    ):
        raise ValueError("Повторная сборка изменила результат")
    scenes = draft.scenes
    grouped: dict[str, list[int]] = defaultdict(list)
    for n, reason in sorted(draft.excluded.items()):
        grouped[reason].append(n)
    numbers = {p.page for p in document.pages}
    included = {int(k.split(".")[0]) for s in scenes.values() for k in s.views}
    if included & draft.excluded.keys() or included | draft.excluded.keys() != numbers:
        raise ValueError("Нарушена полнота отчёта")
    # Отдельный проход: tracemalloc сильно замедляет измерение времени.
    tracemalloc.start()
    try:
        cache = cad_site_auto.ProjectionCache()
        run()
        _, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    passport = draft.passport
    studies = [a for p in passport.plans.values() for a in p.axes]
    pairs = [pair for p in passport.plans.values() for pair in p.pairs]
    result: dict[str, object] = {
        "pdf": case.pdf,
        "masks": case.masks,
        "generator": document.generator_version,
        "pages": len(numbers),
        "kinds": dict(Counter(p.sheet.kind or "unknown" for p in document.pages)),
        "ocr_pages": len(numbers.intersection(b[0] for b in case.blocks)),
        "ocr_matched": sorted(draft.text_checked & included),
        "passport": {
            "schedule_links": sum(p.schedule is not None for p in passport.plans.values()),
            "conflicts": sorted(n for n, p in passport.plans.items() if p.issues),
            "series_views": len(studies),
            "scale_candidates": sum(a.candidate_mm_per_pt is not None for a in studies),
            "floor_candidates": len(pairs),
            "aligned_candidates": sum(pair.residual_mm is not None for pair in pairs),
            "missing": {g: v.missing for g, v in passport.grids.items()},
            "gaps": {g: v.gaps for g, v in passport.grids.items()},
        },
        "used_pages": sorted(included),
        "excluded": dict(grouped),
        "fragment_review": cad_site_auto.fragment_sets(document),
        "fragment_alignment": site_details.fragment_details(document, passport),
        "grids": len(scenes),
        "levels": sum(len(s.levels) for s in scenes.values()),
        "links": sum(r.vertical_top_mm is not None for s in scenes.values() for r in s.levels),
        "score": _score(case, scenes),
        "load_ms": round(1000 * (ready - start), 2),
        "build_ms": round(1000 * (cold - ready), 2),
        "repeat_ms": round(1000 * (warm - cold), 2),
        "reused_views": repeat.reused,
        "build_python_peak_bytes": peak,
        "accepted": False,
    }
    out.mkdir()
    if not snapshot and scenes:
        proposals = _recovery(document, case, draft, cache)
        if proposals:
            (out / "recovery.json").write_text(
                json.dumps(proposals, ensure_ascii=False, allow_nan=False), encoding="utf-8"
            )
    # Не восстанавливаем перенос из готовой плиты: ошибка её положения тогда
    # исчезнет при обратном проецировании. Здесь базис именно осей, до рендера.
    frames = {
        key: {
            "size_pt": value.frame.size_pt,
            "mm_per_pt": value.frame.mm_per_pt,
            "offset_mm": value.frame.offset_mm,
            "rotation": value.rotation,
        }
        for key, value in cache.views.items()
    }
    (out / "frames.json").write_text(
        json.dumps({"masks": case.masks, "pdf": case.pdf, "views": frames}, allow_nan=False),
        encoding="utf-8",
    )
    if snapshot:
        details = site_details.line_details(document, snapshot, draft)
        details["masks"] = case.masks
        (out / "details.json").write_text(
            json.dumps(details, ensure_ascii=False, allow_nan=False), encoding="utf-8"
        )
    if pairs:
        request = site_pairs.prepare(document, passport, case.pdf, case.blocks)
        (out / "pairs.json").write_text(
            json.dumps(request, ensure_ascii=False, allow_nan=False, indent=2), encoding="utf-8"
        )
    # Привязка дана только контролёру. Она не участвует в извлечении и сборке.
    exported = passport.model_dump(mode="json")
    for number, cut in case.cuts.items():
        sections = [s for s in exported["sections"] if s["target"] == number]
        if len(sections) != 1:
            raise ValueError(f"Нет однозначной ссылки паспорта на разрез {number}")
        sections[0]["cut"] = cut.model_dump(mode="json")
    (out / "passport.json").write_text(
        json.dumps(exported, ensure_ascii=False, allow_nan=False, indent=2), encoding="utf-8"
    )
    (out / "scenes.json").write_bytes(TypeAdapter(dict[str, CadMaskSiteRead]).dump_json(scenes))
    observed = automatic(case.pdf, case.fingerprint(), scenes)
    for page in document.pages:
        for key, scale in page.diagnostics.view_scales.items():
            observed.scales_mm_per_pt[f"{page.page}.{key}"] = (
                scale.mm_per_pt if scale.confirmed else None
            )
        if not page.diagnostics.view_scales and page.scale:
            # В линейном срезе _line_frame добавляет локальную сетку только в
            # рабочую копию. Ошибка привязки не должна скрывать подтверждение листа.
            scope = "sheet"
            if snapshot:
                try:
                    _, grid, _ = cad_site_auto._line_frame(page, snapshot)
                except ValueError:
                    pass
                else:
                    scope = f"1.{grid}"
            if scope != "sheet" or not page.diagnostics.region_candidates or page.scale.confirmed:
                observed.scales_mm_per_pt[f"{page.page}.{scope}"] = (
                    page.scale.mm_per_pt if page.scale.confirmed else None
                )
    (out / "raw.json").write_text(observed.model_dump_json(), encoding="utf-8")
    result["acceptance"] = score(_truth(root), observed)
    (out / "report.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    return result


def compare(roots: list[Path], plan: Comparison) -> dict[str, object]:
    """Один срез времени на всех участников; пропуск не сокращает общий набор."""
    if not {"baseline", "candidate"} <= plan.versions.keys():
        raise ValueError("Нужны baseline и candidate")
    if (plan.phase == "budget") != (plan.budget_minutes is not None):
        raise ValueError("Общий бюджет нужен только для budget")
    groups: dict[str, dict[str, dict[str, object]]] = defaultdict(dict)
    projects: set[tuple[str, str]] = set()
    pdfs: set[str] = set()
    blocked: list[str] = []
    for root in roots:
        case, _, _ = _load(root)
        truth = _truth(root)
        if truth is None:
            blocked.append(f"{case.pdf}: missing_truth")
            continue
        key = truth.discipline, truth.project
        if key in projects or case.pdf in pdfs:
            raise ValueError("Повтор проекта в разделе или PDF")
        projects.add(key)
        pdfs.add(case.pdf)
        for name in plan.versions:
            path = root / name / f"{plan.phase}.json"
            if not path.exists():
                blocked.append(f"{case.pdf}: {name}: missing_snapshot")
                continue
            run = Snapshot.model_validate_json(_read(path))
            if run.inputs != case.fingerprint() or run.pdf != case.pdf:
                raise ValueError("Разные входы сравнения")
            if plan.phase != "final" and run.manual_minutes != (plan.budget_minutes or 0):
                raise ValueError("Разный бюджет времени")
            report = score(truth, run, plan.minimum)
            report["inputs"] = run.inputs
            report["truth_sha256"] = hashlib.sha256(truth.model_dump_json().encode()).hexdigest()
            if report["status"] == "BLOCKED" or any(
                value is None for value in (run.elapsed_minutes, run.manual_minutes)
            ):
                blocked.append(f"{case.pdf}: {name}: incomplete_evidence_or_time")
            groups[f"{truth.discipline}/{name}"][truth.project] = report
    summaries: dict[str, object] = {}
    if roots and not blocked:
        for group, reports in groups.items():
            times = {
                project: value
                for project, report in reports.items()
                if isinstance(value := report["minutes_per_accepted"], float)
            }
            failed = sorted(reports.keys() - times.keys())
            summary: dict[str, object] = {
                "eligible": ratio(len(times), len(reports)),
                "no_model_projects": ratio(
                    sum(r["project_no_model"] is True for r in reports.values()), len(reports)
                ),
                "failed_projects": failed,
                "median_minutes": None if failed else median(times.values()),
                "worst_minutes": None if failed else max(times.values()),
                "worst_project": None if failed else max(times, key=times.__getitem__),
            }
            elapsed = {
                project: value
                for project, report in reports.items()
                if isinstance(value := report["elapsed_minutes"], float)
            }
            summary["elapsed_minutes"] = {
                "median": median(elapsed.values()),
                "worst": max(elapsed.values()),
                "worst_project": max(elapsed, key=elapsed.__getitem__),
            }
            discipline, participant = group.split("/")
            if plan.phase == "final" and participant != "baseline":
                # Сравниваем парно, не делим две независимые медианы.
                base = groups[f"{discipline}/baseline"]
                savings = {
                    project: 1 - minutes / previous
                    for project, minutes in times.items()
                    if isinstance(previous := base[project]["minutes_per_accepted"], float)
                    and previous > 0
                }
                missing = sorted(reports.keys() - savings.keys())
                summary["manual_savings"] = {
                    "by_project": savings,
                    "unavailable": missing,
                    "median": None if missing else median(savings.values()),
                    "worst": None if missing else min(savings.values()),
                    "worst_project": None if missing else min(savings, key=savings.__getitem__),
                    "all_at_least_70_percent": None
                    if missing
                    else min(savings.values()) >= 0.7 - 1e-12,
                }
            for metric in (
                "accepted",
                "correct",
                "completeness",
                "floor_view_matches",
                "geometry_and_z",
                "scale_accuracy",
            ):
                coverage = {
                    project: float(v["value"])
                    for project, report in reports.items()
                    if isinstance(v := report[metric], dict)
                }
                summary[metric] = {
                    "median": median(coverage.values()),
                    "worst_project": min(coverage, key=coverage.__getitem__),
                    "worst": min(coverage.values()),
                }
            summaries[group] = summary
    return {
        "status": "BLOCKED" if blocked or not roots else "MEASURED",
        "blocked": blocked,
        "plan": plan.model_dump(),
        "projects": groups,
        "summary": summaries,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cases", type=Path, nargs="+")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--compare", type=Path, help="План сравнения готовых снимков")
    args = parser.parse_args()
    args.out.mkdir()
    if args.compare:
        plan = Comparison.model_validate_json(_read(args.compare))
        comparison = compare(args.cases, plan)
        (args.out / "comparison.json").write_text(
            json.dumps(comparison, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8"
        )
        print(comparison["status"])
        return
    for index, root in enumerate(args.cases, 1):
        report = benchmark(root, args.out / str(index))
        print(json.dumps(report, ensure_ascii=False))


if __name__ == "__main__":
    main()
