"""Прогон набора листов: set.json -> результаты по листам и сводка.

set.json (вне git) — список объектов (или {"sheets": [...]}) с полями:
id; rows_json — выгрузка строк jobs (JSON-список); artifacts_dir — каталог
<job_id>/attempt-N/views/pNNN_vMM/{walls,scale}.json; reference_walls — эталонный walls.json
(необязательно); root_job_id — корневой convert, id или префикс (необязательно; по умолчанию —
последний корень); reference_raster — файл растрового эталона по типам легенды
(ref_raster.json, необязательно); ignore_regions_pt — зоны исключения [[x0, y0, x1, y1], ...]
в pt PDF (вычитаются из pred и из эталона; нужны вместе с reference_raster). Относительные
пути считаются от каталога set.json.
"""

from dataclasses import dataclass
from pathlib import Path

from .artifacts import find_artifact, load_scale
from .chain import build_chain, pages_of, parse_jobs, pick_final_walls, select_root, summarize_chain
from .compare import DEFAULT_GRID_MM, compare_by_type, compare_walls
from .compare_doors import DEFAULT_DOOR_TOL_MM
from .jsonx import Json, JsonObject, arr, load_json, num, obj, text
from .models import SheetResult
from .refraster import RefRaster, load_ref_raster
from .walls_metrics import compute_metrics

SCHEMA = "quantor.benchmark_outline.v2"
TARGET_COST_USD = 1.5
TARGET_MINUTES = 5.0


@dataclass(frozen=True)
class SheetSpec:
    id: str
    rows_json: Path
    artifacts_dir: Path
    reference_walls: Path | None
    root_job_id: str | None
    reference_raster: Path | None = None
    ignore_regions_pt: tuple[tuple[float, float, float, float], ...] = ()


@dataclass(frozen=True)
class Targets:
    cost_usd: float
    minutes: float


@dataclass(frozen=True)
class Summary:
    sheets: int
    with_chain: int
    mean_cost_usd: float | None
    mean_minutes: float | None
    within_cost: int
    within_minutes: int
    with_reference: int
    with_raster_reference: int


@dataclass(frozen=True)
class SetResult:
    schema: str
    targets: Targets
    summary: Summary
    sheets: list[SheetResult]


def _regions(raw: Json, path: Path, sheet_id: str) -> tuple[tuple[float, float, float, float], ...]:
    regions: list[tuple[float, float, float, float]] = []
    for item in arr(raw):
        values = [num(v) for v in arr(item)]
        if len(values) != 4 or any(v is None for v in values):
            raise ValueError(f"{path}: лист {sheet_id}: ignore_regions_pt — списки из 4 чисел")
        x0, y0, x1, y1 = (v for v in values if v is not None)
        regions.append((min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)))
    return tuple(regions)


def load_set(path: Path) -> list[SheetSpec]:
    data = load_json(path)
    items = arr(obj(data).get("sheets")) if isinstance(data, dict) else arr(data)
    base = path.parent
    specs: list[SheetSpec] = []
    for raw in items:
        item = obj(raw)
        sheet_id, rows, art = (text(item.get(k)) for k in ("id", "rows_json", "artifacts_dir"))
        if not sheet_id or not rows or not art:
            raise ValueError(f"{path}: у листа обязательны id, rows_json, artifacts_dir")
        ref = text(item.get("reference_walls"))
        raster = text(item.get("reference_raster"))
        regions = _regions(item.get("ignore_regions_pt"), path, sheet_id)
        if regions and not raster:
            raise ValueError(f"{path}: лист {sheet_id}: ignore_regions_pt без reference_raster")
        specs.append(
            SheetSpec(
                id=sheet_id,
                rows_json=base / rows,
                artifacts_dir=base / art,
                reference_walls=base / ref if ref else None,
                root_job_id=text(item.get("root_job_id")),
                reference_raster=base / raster if raster else None,
                ignore_regions_pt=regions,
            )
        )
    if len({s.id for s in specs}) != len(specs):
        raise ValueError(f"{path}: id листов повторяются")
    return specs


def _walls(path: Path) -> JsonObject:
    return obj(load_json(path))


def _frame_note(ref: RefRaster, view_frame: list[Json]) -> str | None:
    """Предупреждение, если кадр walls-задания (x0, y0, мм/пт) не совпадает с кадром эталона."""
    frame = [num(v) for v in view_frame]
    if len(frame) != 3 or any(v is None for v in frame):
        return None
    x0, y0, k = (v for v in frame if v is not None)
    same = (
        abs(x0 - ref.origin_pt[0]) < 0.01
        and abs(y0 - ref.origin_pt[1]) < 0.01
        and abs(k - ref.mm_per_pt) / ref.mm_per_pt < 1e-5
    )
    if same:
        return None
    return (
        f"кадр walls-задания ({x0:g}, {y0:g}, {k:g} мм/пт) не совпадает с кадром эталона"
        f" ({ref.origin_pt[0]:g}, {ref.origin_pt[1]:g}, {ref.mm_per_pt:g}): сравнение по типам"
        " недостоверно"
    )


def run_sheet(
    spec: SheetSpec,
    grid_mm: float = DEFAULT_GRID_MM,
    door_tol_mm: float = DEFAULT_DOOR_TOL_MM,
) -> SheetResult:
    jobs = parse_jobs(load_json(spec.rows_json))
    root = select_root(jobs, spec.root_job_id)
    chain = build_chain(jobs, root)
    pages = sorted(pages_of(root))
    page = pages[0] if pages else None
    notes: list[str] = []

    def walls_path(job_id: str) -> Path | None:
        return find_artifact(spec.artifacts_dir, job_id, "walls.json", page)

    final = pick_final_walls(chain, lambda job_id: walls_path(job_id) is not None)
    if final is None:
        notes.append("в цепочке нет успешного cad_walls с walls.json")
    scale = load_scale(
        find_artifact(spec.artifacts_dir, root.id, "scale.json", page),
        root.payload,
        final.payload if final else None,
    )
    chain_result = summarize_chain(root, chain, final, scale)
    metrics = comparison = raster_comparison = None
    final_path = walls_path(final.id) if final else None
    if final_path is not None:
        walls = _walls(final_path)
        metrics = compute_metrics(walls)
        if spec.reference_walls is not None:
            comparison = compare_walls(walls, _walls(spec.reference_walls), grid_mm, door_tol_mm)
        if spec.reference_raster is not None:
            ref_raster = load_ref_raster(spec.reference_raster)
            raster_comparison = compare_by_type(
                walls, ref_raster, [list(r) for r in spec.ignore_regions_pt], door_tol_mm
            )
            frame_note = _frame_note(
                ref_raster, arr(final.payload.get("view_frame") if final else None)
            )
            if frame_note:
                notes.append(frame_note)
    return SheetResult(spec.id, chain_result, metrics, comparison, notes, raster_comparison)


def summarize(sheets: list[SheetResult]) -> Summary:
    chains = [s.chain for s in sheets if s.chain is not None]
    return Summary(
        sheets=len(sheets),
        with_chain=len(chains),
        mean_cost_usd=round(sum(c.cost_usd for c in chains) / len(chains), 4) if chains else None,
        mean_minutes=round(sum(c.minutes for c in chains) / len(chains), 3) if chains else None,
        within_cost=sum(1 for c in chains if c.cost_usd <= TARGET_COST_USD),
        within_minutes=sum(1 for c in chains if c.minutes <= TARGET_MINUTES),
        with_reference=sum(1 for s in sheets if s.comparison is not None),
        with_raster_reference=sum(1 for s in sheets if s.raster_comparison is not None),
    )


def run_set(
    specs: list[SheetSpec],
    grid_mm: float = DEFAULT_GRID_MM,
    door_tol_mm: float = DEFAULT_DOOR_TOL_MM,
) -> SetResult:
    sheets = [run_sheet(s, grid_mm, door_tol_mm) for s in specs]
    return SetResult(SCHEMA, Targets(TARGET_COST_USD, TARGET_MINUTES), summarize(sheets), sheets)
