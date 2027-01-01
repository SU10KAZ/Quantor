"""Монолит КР (`cad_monolith`): постановка задания, cad-worker, публикация масок и листов.

Генератор не нужен: `cad_monolith/run_monolith.py` подменён заглушкой, которая пишет
`monolith_pages.json` (синтетика) по CLI-контракту (`--pdf`, `--pages`, `--params`, `--out`).
"""

from __future__ import annotations

import hashlib
import json
import sys
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.cad_worker import HANDLERS, monolith_ai_calibrate, monolith_handler
from app.cad_worker.handler import CadError
from app.cad_worker.monolith_handler import (
    _apply_region_filters,
    _argv,
    _confirmed_scale_factor,
    _effective_pages,
    _requested_stage_mode,
    _sheet_summary,
    _verified_output,
    execute_cad_monolith,
)
from app.contracts.cad_monolith import (
    CadMonolithSheetHints,
    MonolithAxesMeta,
    MonolithDiagnosticsFile,
    MonolithElementFile,
    MonolithPageFile,
    MonolithPagesFile,
    MonolithScaleMeta,
    MonolithSheetMeta,
    MonolithStageMode,
)
from app.core.config import Settings
from app.domain import URGENT_JOB_TYPES, JobStatus, JobType, RegionShape
from app.errors import DomainError, ErrorCode
from app.main import create_app
from app.models import Job, Region, Sheet, Workspace
from app.models.cad_monolith import CadMonolithSheet
from app.services import cad as cad_service
from app.services import cad_monolith, cad_pins
from app.services import jobs as jobs_service
from app.services.cad_monolith_regions import SheetRegionContext
from tests.conftest import FakeObjectStorage, clean_settings, make_context
from tests.test_cad_qa import BROKEN_PDF, _upload

PARAMS = {"min_wall_area_m2": {"value": 0.1, "unit": "m2", "source": "assumed"}}

STUB = """
import argparse, json, pathlib, sys

parser = argparse.ArgumentParser()
parser.add_argument("--pdf")
parser.add_argument("--pages", nargs="*")
parser.add_argument("--scale", action="append", default=[])
parser.add_argument("--axes-only", action="store_true")
parser.add_argument("--plan-regions")
parser.add_argument("--params")
parser.add_argument("--profile", default=None)
parser.add_argument("--calibrate", default=None)
parser.add_argument("--out", default=None)
args = parser.parse_args()
here = pathlib.Path(__file__).parent
mode = (here / "mode").read_text().strip() if (here / "mode").exists() else ""
for name in ("pdf", "params"):
    if not pathlib.Path(getattr(args, name)).is_file():
        print(json.dumps({"code": "input_missing", "message": name}), file=sys.stderr)
        sys.exit(2)
if args.calibrate:
    cal_dir = pathlib.Path(args.calibrate)
    cal_dir.mkdir(parents=True, exist_ok=True)
    sample_pages = [int(p) for p in args.pages] if args.pages else [1]
    (cal_dir / "volume_probe.json").write_text(
        json.dumps(
            {
                "schema": "cad_monolith.volume_probe.v1",
                "sample_pages": sample_pages,
                "pages": [],
            }
        ),
        encoding="utf-8",
    )
    (cal_dir / "volume_profile.draft.json").write_text(
        json.dumps({
            "schema": "cad_monolith.volume_profile.v1",
            "name": "kr_draft",
            "source": "auto_probe",
            "overrides": {"axis_letters": "АБВ"},
            "hints": {"hatch_target_angle_deg": 45.0},
        }),
        encoding="utf-8",
    )
    (cal_dir / "ai_calibrate_prompt.txt").write_text("calibrate prompt", encoding="utf-8")
    for p in sample_pages[:3]:
        (cal_dir / f"preview_p{p}.png").write_bytes(b"\\x89PNG\\r\\n\\x1a\\npreview")
    (here / "calibrate_args.json").write_text(json.dumps({"pages": args.pages}), encoding="utf-8")
    sys.exit(0)
scales_seen = {}
for item in args.scale:
    page_str, sep, scale_path = item.partition("=")
    if not sep or not pathlib.Path(scale_path).is_file():
        print(json.dumps({"code": "scale_missing", "message": item}), file=sys.stderr)
        sys.exit(2)
    scales_seen[int(page_str)] = json.loads(pathlib.Path(scale_path).read_text(encoding="utf-8"))
profile_seen = None
if args.profile:
    profile_seen = json.loads(pathlib.Path(args.profile).read_text(encoding="utf-8"))
out_dir = pathlib.Path(args.out)
out_dir.mkdir(parents=True, exist_ok=True)
(here / "args.json").write_text(json.dumps({
    "pages": args.pages,
    "scales": scales_seen,
    "profile": profile_seen,
    "out_is_dir": out_dir.is_dir(),
    "params_name": pathlib.Path(args.params).name,
}))
if mode == "fail":
    print("служебная строка", file=sys.stderr)
    print(json.dumps({"code": "monolith_input_error", "message": "pdf has no sheets"}),
          file=sys.stderr)
    sys.exit(2)

pages = [
    {
        "page": 1,
        "status": "ok",
        "sheet": {
            "kind": "vertical",
            "mode": "vector_hatch",
            "title": "Схема расположения стен на отм. +3.300",
            "title_elevations": [3.3],
        },
        "axes": {
            "x_pt": {"1": 100.0, "2": 400.0},
            "y_pt": {"А": 120.0, "Б": 360.0},
            "origin": {"x_axis": "1", "y_axis": "А"},
            "rotation_deg": 0,
            "coord_base": {"buildings": {"k2": {}, "k1": {}}},
        },
        "scale": {
            "status": "confirmed" if 1 in scales_seen else "unconfirmed",
            "mm_per_pt": scales_seen[1]["mm_per_pdf_point_fitted"] if 1 in scales_seen else None,
            "source": scales_seen[1]["source"] if 1 in scales_seen else None,
            "engine_status": scales_seen[1]["status"] if 1 in scales_seen else None,
        },
        "elements": [
            {
                "id": "p1_w1",
                "class": "wall",
                "area_m2": 12.5,
                "polygons_pt": [[[[10.0, 10.0], [100.0, 10.0], [100.0, 30.0], [10.0, 30.0]]]],
                "details": {"thickness_mm": 200},
            },
            {
                "id": "p1_empty",
                "class": "column",
                "area_m2": None,
                "polygons_pt": [],
                "details": {},
            },
        ],
        "totals": {"wall": {"n": 1, "area_m2": 12.5}},
        "diagnostics": {
            "page_size_pt": [1190.55, 841.89],
            "rotation": 0,
            "window_pt": [0.0, 0.0, 1190.55, 841.89],
        },
    },
    {
        "page": 2,
        "status": "no_elements",
        "sheet": {
            "kind": "horizontal",
            "mode": "revit_raster_tiles",
            "title": "Плита перекрытия",
            "title_elevations": [],
        },
        "axes": {"coord_base": {"buildings": {}}},
        "elements": [],
        "totals": {},
        "diagnostics": {"page_size_pt": [1190.55, 841.89], "rotation": 90, "window_pt": None},
    },
]
if mode in ("closed", "changed_closed", "extended"):
    pages[0]["elements"][0]["polygons_pt"][0][0].append([10.0, 10.0])
if mode == "changed_closed":
    pages[0]["elements"][0]["polygons_pt"][0][0][1][0] = 90
if mode == "extended":
    pages[1]["status"] = "ok"
    pages[1]["elements"] = [dict(pages[0]["elements"][0], id="p2_s", **{"class": "slab"})]
    pages[1]["totals"] = {"slab": {"n": 1}}
if args.pages:
    wanted = {int(p) for p in args.pages}
    pages = [p for p in pages if p["page"] in wanted]
if mode == "bad_page":
    pages[0]["page"] = 7
if mode == "changed":
    pages[0]["elements"][0]["polygons_pt"][0][0][0][0] = 15
if args.plan_regions:
    assert args.axes_only and not args.scale and not args.profile
    inputs = json.loads(pathlib.Path(args.plan_regions).read_bytes())
    assert inputs["schema"] == "cad_monolith.plan_regions.v1"
    assert sorted(inputs["pages"]) == sorted(args.pages)
    if mode in ("divided", "divided_gap"):
        # Движок делит общую рамку двух планов; со щелью между колонками ответ не принимается.
        inputs["pages"] = {n: [part for l,t,r,b in views for part in (
            [l,t,(l+r)/2,b], [(l+r)/2+(0.01 if mode == "divided_gap" else 0),t,r,b])]
            for n,views in inputs["pages"].items()}
    for page in pages:
        page["sheet"]["mode"] = "axes_only"
        page["status"] = "scale_unconfirmed"
        page["elements"], page["totals"] = [], {}
        # Локальная сетка вида не наследует список корпусов полистовой сетки.
        grid = {k: v for k, v in page["axes"].items() if k != "coord_base"}
        page["diagnostics"]["region_candidates"] = [
            {"roi": i, "bounds_norm": bounds, "axes": grid, "building_axes": {"1": grid},
             "line_confirmed_marks": ["1","2","А","Б"] if mode != "missing_line" else ["1"]}
            for i,bounds in enumerate(inputs["pages"][str(page["page"])],1)
        ]
        if mode == "wrong_roi":
            page["diagnostics"]["region_candidates"][0]["roi"] = 2
        if mode == "multi_grid":
            view = page["diagnostics"]["region_candidates"][0]
            view["primary_building"] = "1"
            view["building_axes"]["2"] = dict(grid, x_pt={"3": 600, "4": 800})
            view["line_confirmed_marks"].extend(["3","4"])
if mode == "nan":
    pages[0]["elements"][0]["area_m2"] = float("nan")
if mode == "nul":
    pages[0]["sheet"]["title"] = "Стены\\u0000"

doc = {
    "schema": "cad_monolith.pages.v0" if mode == "bad_schema" else "cad_monolith.pages.v1",
    "generator_version": "cad_monolith.v9.9" if mode == "bad_version" else "cad_monolith.v0.2",
    "pages": pages,
}
(out_dir / "monolith_pages.json").write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
"""


@pytest.fixture
def monolith_tools(tmp_path: Path) -> Path:
    """Параметры и заглушка CLI монолита."""
    root = tmp_path / "tools" / "cad_monolith"
    (root / "params").mkdir(parents=True)
    (root / "params" / "v1.json").write_text(json.dumps(PARAMS), encoding="utf-8")
    (root / "run_monolith.py").write_text(STUB, encoding="utf-8")
    return root


def _write_pins(
    tmp_path: Path,
    params: Path | None,
    *,
    supports_axes_only: object = None,
    supports_plan_regions: bool = False,
) -> str:
    generators: dict[str, Any] = {"path": "generators"}
    if params is not None:
        raw = params.read_bytes()
        generators["cad_monolith"] = {
            "generator_version": "cad_monolith.v0.2",
            "params_path": f"generators/cad_monolith/params/{params.name}",
            "params_sha256": hashlib.sha256(raw).hexdigest(),
            "params_canonical_sha256": cad_service.params_sha256(json.loads(raw)),
        }
        if supports_axes_only is not None:
            generators["cad_monolith"]["supports_axes_only"] = supports_axes_only
        if supports_plan_regions:
            generators["cad_monolith"]["supports_plan_regions"] = True
    target = tmp_path / "pins.json"
    target.write_text(
        json.dumps({"schema": "quantor.cad_engine.pins.v1", "generators": generators}),
        encoding="utf-8",
    )
    return str(target)


def monolith_settings(
    tools: Path, tmp_path: Path, *, flag: bool = True, pinned: bool = True
) -> Settings:
    return clean_settings(
        environment="test",
        feature_flags="cad.export=true" if flag else "",
        cad_engine_python=sys.executable,
        cad_monolith_runner=str(tools / "run_monolith.py"),
        cad_monolith_params=str(tools / "params" / "v1.json"),
        cad_engine_pins=_write_pins(tmp_path, tools / "params" / "v1.json" if pinned else None),
        cad_work_root=str(tmp_path / "work"),
        cad_total_timeout_seconds=60,
    )


async def _run_worker(
    session: AsyncSession, storage: FakeObjectStorage, settings: Settings, job_id: str
) -> Job:
    job = await jobs_service.claim(
        session,
        worker_id="cad-monolith-test",
        job_types=[t.value for t in HANDLERS],
        lease_seconds=600,
    )
    await session.commit()
    assert job is not None and str(job.id) == job_id
    handler = HANDLERS[job.job_type]
    assert handler is execute_cad_monolith
    job = await handler(session, job, storage, settings)
    await session.commit()
    return job


async def _queued_before_replacement(
    session: AsyncSession, job_id: str, legacy: list[int] | None = None
) -> None:
    """Повтор из очереди до разрешения заменять контуры: действует побайтовая защита."""
    job = await session.get(Job, uuid.UUID(job_id))
    assert job is not None and job.payload["replace_masks"] is True
    assert job.payload["legacy_view_pages"] == []
    payload = {k: v for k, v in job.payload.items() if k != "replace_masks"}
    job.payload = {**payload, "legacy_view_pages": legacy or []}
    await session.commit()


def _base_url(project_id: str, revision_id: str) -> str:
    return f"/api/v1/projects/{project_id}/revisions/{revision_id}/cad/monolith"


def _set_mode(tools: Path, mode: str) -> None:
    (tools / "mode").write_text(mode, encoding="utf-8")


# ------------------------------------------------------------------ без базы


def test_monolith_routes_and_job_type_are_registered() -> None:
    paths = create_app(clean_settings()).openapi()["paths"]
    base = "/api/v1/projects/{project_id}/revisions/{revision_id}/cad/monolith"
    assert f"{base}/jobs" in paths
    assert "post" in paths[f"{base}/jobs"]
    assert f"{base}/sheets" in paths
    assert f"{base}/sheets/{{page_index}}/masks" in paths
    assert f"{base}/sheets/{{page_index}}" in paths
    assert HANDLERS[JobType.CAD_MONOLITH] is execute_cad_monolith
    assert JobType.CAD_MONOLITH.value == "cad_monolith"
    assert JobType.CAD_MONOLITH in URGENT_JOB_TYPES


def test_idempotency_key_depends_on_pages_params_and_version_but_not_on_order() -> None:
    revision = uuid.uuid4()

    def key(pages: list[int] | None, params: str = "p", version: str = "v") -> str:
        return cad_monolith.idempotency_key(
            revision, params_sha256=params, generator_version=version, page_indexes=pages
        )

    assert key([3, 1, 2]) == key([1, 2, 3])
    assert key(None).startswith("cadmonolith:")
    assert len({key(None), key([1]), key([1, 2]), key([1], "q"), key([1], "p", "w")}) == 5


def test_real_pins_contains_cad_monolith() -> None:
    params = cad_monolith.load_params(clean_settings())
    assert params.generator_version.startswith("cad_monolith.v")
    assert params.sha256 == "b59674b29942b384c132262f519093d11d9428e68011315c0fbacf1e685a4a04"


def test_normalized_pages_and_masks_storage_key() -> None:
    assert cad_monolith.normalized_pages(None) is None
    assert cad_monolith.normalized_pages([3, 1, 2]) == [1, 2, 3]
    with pytest.raises(DomainError):
        cad_monolith.normalized_pages([0, 1])
    with pytest.raises(DomainError):
        cad_monolith.normalized_pages([1, 1])
    ws, proj, rev, job_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    assert (
        cad_monolith.masks_storage_key(ws, proj, rev, job_id, 2, 7)
        == f"workspaces/{ws}/projects/{proj}/revisions/{rev}"
        f"/cad_monolith/{job_id}/attempt-2/p0007.json"
    )
    artifact_key = cad_service.artifact_storage_key(rev, job_id, 1, "monolith_pages.json")
    assert artifact_key == f"revisions/{rev}/cad/{job_id}/attempt-1/monolith_pages.json"


def test_normalize_sheet_kind_and_extraction_mode_for_real_generator_values() -> None:
    assert cad_monolith.normalize_sheet_kind("vertical") == "vertical"
    assert cad_monolith.normalize_sheet_kind("horizontal") == "horizontal"
    assert cad_monolith.normalize_sheet_kind("foundation") == "foundation"
    assert cad_monolith.normalize_sheet_kind("combined") == "combined"
    assert cad_monolith.normalize_sheet_kind(None) == "unknown"
    assert cad_monolith.normalize_sheet_kind("unexpected") == "unknown"

    assert cad_monolith.normalize_extraction_mode("hatch", "vertical") == "vector_hatch"
    assert cad_monolith.normalize_extraction_mode("mixed", "vertical") == "mixed"
    assert cad_monolith.normalize_extraction_mode("single_raster", "horizontal") == "single_raster"
    assert cad_monolith.normalize_extraction_mode("legend", "vertical") == "vector_legend"
    assert cad_monolith.normalize_extraction_mode("vector_legend", "vertical") == "vector_legend"
    assert cad_monolith.normalize_extraction_mode("slab", "horizontal") == "vector_fill"
    assert cad_monolith.normalize_extraction_mode("fillzones", "vertical") == "vector_fill"
    assert cad_monolith.normalize_extraction_mode("combined", "vertical") == "vector_hatch"
    assert cad_monolith.normalize_extraction_mode("combined", "horizontal") == "vector_fill"
    assert (
        cad_monolith.normalize_extraction_mode("revit_raster_tiles", "vertical")
        == "revit_raster_tiles"
    )
    assert cad_monolith.normalize_extraction_mode(None, "vertical") == "vector_hatch"
    assert cad_monolith.normalize_extraction_mode(None, "foundation") == "vector_fill"


def test_verified_output_validates_contract_and_rejects_bad_files(tmp_path: Path) -> None:
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    with pytest.raises(CadError):
        _verified_output(out_dir, None, "cad_monolith.v0.2")

    valid_doc: dict[str, Any] = {
        "schema": "cad_monolith.pages.v1",
        "generator_version": "cad_monolith.v0.2",
        "pages": [
            {
                "page": 1,
                "status": "ok",
                "sheet": {"kind": "vertical", "mode": "vector_hatch", "title": "План"},
                "elements": [],
                "totals": {},
                "diagnostics": {"page_size_pt": [100.0, 200.0], "rotation": 0},
            }
        ],
    }
    target = out_dir / "monolith_pages.json"
    target.write_text(json.dumps(valid_doc), encoding="utf-8")
    files, parsed = _verified_output(out_dir, [1], "cad_monolith.v0.2")
    assert len(files) == 1 and files[0]["name"] == "monolith_pages.json"
    assert len(parsed.pages) == 1 and parsed.pages[0].page == 1

    # Неверная версия / страницы вне задания / NUL / неверная схема.
    with pytest.raises(CadError):
        _verified_output(out_dir, [1], "cad_monolith.v9.9")
    with pytest.raises(CadError):
        _verified_output(out_dir, [2], "cad_monolith.v0.2")

    bad_nul = json.loads(json.dumps(valid_doc))
    bad_nul["pages"][0]["sheet"]["title"] = "План\u0000"
    target.write_text(json.dumps(bad_nul), encoding="utf-8")
    with pytest.raises(CadError):
        _verified_output(out_dir, None, "cad_monolith.v0.2")

    bad_schema = json.loads(json.dumps(valid_doc))
    bad_schema["schema"] = "cad_monolith.pages.v0"
    target.write_text(json.dumps(bad_schema), encoding="utf-8")
    with pytest.raises(CadError):
        _verified_output(out_dir, None, "cad_monolith.v0.2")

    dup_pages = json.loads(json.dumps(valid_doc))
    dup_pages["pages"].append(json.loads(json.dumps(valid_doc["pages"][0])))
    target.write_text(json.dumps(dup_pages), encoding="utf-8")
    with pytest.raises(CadError):
        _verified_output(out_dir, None, "cad_monolith.v0.2")


def test_indented_output_is_stored_compact_when_only_the_indent_exceeds_the_limit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Том КР2 на 259 листов: 48 МБ с отступами, 24 МБ без них - отказа быть не должно."""
    document: dict[str, Any] = {
        "schema": "cad_monolith.pages.v1",
        "generator_version": "cad_monolith.v0.2",
        "pages": [
            {
                "page": 1,
                "status": "ok",
                "sheet": {"kind": "vertical", "mode": "vector_hatch", "title": "План"},
                "elements": [],
                "totals": {},
                "diagnostics": {"page_size_pt": [100.25, 200.0], "rotation": 0},
            }
        ],
    }
    target = tmp_path / "monolith_pages.json"
    indented = json.dumps(document, ensure_ascii=False, indent=8).encode()
    compact = json.dumps(document, ensure_ascii=False, separators=(",", ":")).encode()

    # В пределе файл не трогаем: его байты - доказательство генератора.
    target.write_bytes(indented)
    _verified_output(tmp_path, [1], "cad_monolith.v0.2")
    assert target.read_bytes() == indented

    monkeypatch.setattr(cad_service, "MAX_JSON_ARTIFACT_BYTES", len(compact))
    files, parsed = _verified_output(tmp_path, [1], "cad_monolith.v0.2")
    assert target.read_bytes() == compact
    assert files == [
        {
            "name": target.name,
            "sha256": hashlib.sha256(compact).hexdigest(),
            "size": len(compact),
        }
    ]
    assert parsed.pages[0].diagnostics.page_size_pt == [100.25, 200.0]

    # Не умещается и без отступов, либо сырой файл сверх своего предела - прежний отказ.
    monkeypatch.setattr(cad_service, "MAX_JSON_ARTIFACT_BYTES", len(compact) - 1)
    target.write_bytes(indented)
    with pytest.raises(CadError, match="больше допустимого размера"):
        _verified_output(tmp_path, [1], "cad_monolith.v0.2")
    monkeypatch.setattr(monolith_handler, "_RAW_PAGES_MAX_BYTES", len(indented) - 1)
    with pytest.raises(CadError, match="больше допустимого размера"):
        _verified_output(tmp_path, [1], "cad_monolith.v0.2")


# ------------------------------------------------------------------ полный цикл


async def test_job_publishes_sheets_masks_and_preserves_approved_status(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    monolith_tools: Path,
    tmp_path: Path,
) -> None:
    settings = monolith_settings(monolith_tools, tmp_path)
    context = make_context()
    async with build_api(context, settings=settings) as api:
        project_id, revision_id = await _upload(api, BROKEN_PDF)
        base = _base_url(project_id, revision_id)

        empty = (await api.get(f"{base}/sheets")).json()
        assert empty["total_sheets"] == 0 and empty["latest_job"] is None

        first_post = await api.post(f"{base}/jobs", json={})
        assert first_post.status_code == 202, first_post.text
        job_id = first_post.json()["job_id"]

        # Идемпотентность без force: возвращается то же задание.
        second_post = await api.post(f"{base}/jobs", json={})
        assert second_post.status_code == 202
        assert second_post.json()["job_id"] == job_id

        queued = (await api.get(f"{base}/sheets")).json()
        assert queued["latest_job"]["job_id"] == job_id
        assert queued["latest_job"]["status"] == "queued"

        job = await _run_worker(db_session, fake_storage, settings, job_id)
        assert job.status is JobStatus.SUCCEEDED, (job.error_code, job.error_message)
        assert not any((tmp_path / "work").rglob("*")), "каталог попытки не удалён"
        args_info = json.loads((monolith_tools / "args.json").read_text())
        assert args_info["pages"] is None and args_info["out_is_dir"] is True

        result = cad_service.result_of(job)
        assert result["result_status"] == cad_monolith.RESULT_READY
        assert result["generator_version"] == "cad_monolith.v0.2"
        assert result["counts"] == {"pages": 2, "with_masks": 1, "elements": 2}
        assert "1" in result["polygons_sha256"]

        expected_mask_key = cad_monolith.masks_storage_key(
            context.tenant,
            uuid.UUID(project_id),
            uuid.UUID(revision_id),
            job.id,
            job.attempt,
            1,
        )
        assert expected_mask_key in fake_storage.objects

        read = (await api.get(f"{base}/sheets")).json()
        assert read["total_sheets"] == 2
        assert read["ready_count"] == 1
        assert read["review_count"] == 1
        assert read["approved_count"] == 0
        assert read["latest_job"]["job_id"] == job_id
        assert read["latest_job"]["status"] == "succeeded"

        p1, p2 = read["sheets"]
        assert p1["page_index"] == 1
        assert p1["sheet_kind"] == "vertical"
        assert p1["extraction_mode"] == "vector_hatch"
        assert p1["mask_status"] == "ready"
        assert p1["building_keys"] == ["k1", "k2"]
        assert p1["elevation_m"] == pytest.approx(3.3)
        assert p1["counts"] == {"wall": 1}
        assert p1["areas_m2"] == {"wall": 12.5}
        assert p1["has_masks"] is True

        assert p2["page_index"] == 2
        assert p2["mask_status"] == "needs_review"
        assert p2["has_masks"] is False

        masks = await api.get(f"{base}/sheets/1/masks")
        assert masks.status_code == 200, masks.text
        masks_body = masks.json()
        assert masks_body["page_index"] == 1
        assert masks_body["page_size_pt"] == [1190.55, 841.89]
        assert len(masks_body["elements"]) == 1
        assert masks_body["elements"][0]["element_class"] == "wall"

        # Утверждаем лист 1 и запускаем повторно с force=True: статус approved сохраняется.
        patched = await api.patch(f"{base}/sheets/1", json={"mask_status": "approved"})
        assert patched.status_code == 200
        assert patched.json()["mask_status"] == "approved"

        forced = await api.post(f"{base}/jobs", json={"force": True})
        assert forced.status_code == 202
        forced_job_id = forced.json()["job_id"]
        assert forced_job_id != job_id

        job2 = await _run_worker(db_session, fake_storage, settings, forced_job_id)
        assert job2.status is JobStatus.SUCCEEDED

        after_rerun = (await api.get(f"{base}/sheets")).json()
        assert after_rerun["approved_count"] == 1
        assert after_rerun["sheets"][0]["mask_status"] == "approved"
        assert after_rerun["latest_job"]["job_id"] == forced_job_id

        (monolith_tools / "mode").write_text("changed")
        changed = await api.post(f"{base}/jobs", json={"force": True})
        job3 = await _run_worker(db_session, fake_storage, settings, changed.json()["job_id"])
        assert job3.status is JobStatus.SUCCEEDED
        rerun = (await api.get(f"{base}/sheets")).json()
        assert rerun["approved_count"] == 0
        assert rerun["sheets"][0]["mask_status"] == "ready"


async def test_subset_pages_and_request_validation(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    monolith_tools: Path,
    tmp_path: Path,
) -> None:
    settings = monolith_settings(monolith_tools, tmp_path)
    async with build_api(make_context(), settings=settings) as api:
        project_id, revision_id = await _upload(api, BROKEN_PDF)
        base = _base_url(project_id, revision_id)

        # Страницы 1-based: 0 недопустим.
        zero_resp = await api.post(f"{base}/jobs", json={"page_indexes": [0]})
        assert zero_resp.status_code == 422

        dup_resp = await api.post(f"{base}/jobs", json={"page_indexes": [1, 1]})
        assert dup_resp.status_code == 422

        ok_resp = await api.post(f"{base}/jobs", json={"page_indexes": [1]})
        assert ok_resp.status_code == 202
        job_id = ok_resp.json()["job_id"]

        job = await _run_worker(db_session, fake_storage, settings, job_id)
        assert job.status is JobStatus.SUCCEEDED
        assert json.loads((monolith_tools / "args.json").read_text())["pages"] == ["1"]

        read = (await api.get(f"{base}/sheets")).json()
        assert read["total_sheets"] == 1
        assert read["sheets"][0]["page_index"] == 1


async def test_feature_flag_and_tenant_isolation(
    build_api: Callable[..., AsyncClient],
    monolith_tools: Path,
    tmp_path: Path,
    second_workspace: Workspace,
) -> None:
    settings_on = monolith_settings(monolith_tools, tmp_path, flag=True)
    settings_off = monolith_settings(monolith_tools, tmp_path, flag=False)
    owner = make_context()
    other = make_context(workspace_id=second_workspace.id)
    async with build_api(owner, settings=settings_on) as api:
        project_id, revision_id = await _upload(api, BROKEN_PDF)
    base = _base_url(project_id, revision_id)

    async with build_api(owner, settings=settings_off) as api_off:
        resp = await api_off.post(f"{base}/jobs", json={})
        assert resp.status_code == 403

    async with build_api(other, settings=settings_on) as api_other:
        resp = await api_other.post(f"{base}/jobs", json={})
        assert resp.status_code == 404


@pytest.mark.parametrize(
    "mode",
    ["fail", "bad_schema", "bad_version", "bad_page", "nul", "nan"],
)
async def test_generator_failure_and_contract_violations_fail_without_publishing(
    mode: str,
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    monolith_tools: Path,
    tmp_path: Path,
) -> None:
    settings = monolith_settings(monolith_tools, tmp_path)
    _set_mode(monolith_tools, mode)
    async with build_api(make_context(), settings=settings) as api:
        project_id, revision_id = await _upload(api, BROKEN_PDF)
        base = _base_url(project_id, revision_id)
        pages = [1] if mode == "bad_page" else None
        resp = await api.post(f"{base}/jobs", json={"page_indexes": pages})
        assert resp.status_code == 202
        job_id = resp.json()["job_id"]

        job = await _run_worker(db_session, fake_storage, settings, job_id)
        assert job.status is JobStatus.FAILED
        assert job.error_code is not None
        if mode == "fail":
            assert "pdf has no sheets" in (job.error_message or "")

        count = await db_session.scalar(
            select(func.count())
            .select_from(CadMonolithSheet)
            .where(CadMonolithSheet.revision_id == uuid.UUID(revision_id))
        )
        assert count == 0


async def _seed_convert_scales(
    session: AsyncSession,
    storage: FakeObjectStorage,
    *,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
    revision_id: uuid.UUID,
    pages_views: dict[int, list[tuple[int, str, str, float]]],
) -> Job:
    """Создать успешное задание `cad_pdf_convert` с `scale.json` в хранилище.

    `pages_views`: `{page_index_0based: [(view_no, status, source, mm_per_pt), ...]}`.
    """
    convert_job = Job(
        id=uuid.uuid4(),
        workspace_id=workspace_id,
        project_id=project_id,
        job_type=JobType.CAD_PDF_CONVERT,
        status=JobStatus.SUCCEEDED,
        attempt=1,
        payload={},
    )
    artifacts: list[dict[str, Any]] = []
    pages_out: list[dict[str, Any]] = []
    for page_index, views in sorted(pages_views.items()):
        views_out: list[dict[str, Any]] = []
        for view_no, status, source, factor in views:
            name = f"{cad_service.view_folder(page_index, view_no)}/scale.json"
            key = cad_service.artifact_storage_key(revision_id, convert_job.id, 1, name)
            raw = json.dumps(
                {
                    "status": status,
                    "source": source,
                    "mm_per_pdf_point_fitted": factor,
                }
            ).encode("utf-8")
            await storage.put_bytes(key, raw, content_type="application/json")
            artifacts.append(
                {
                    "name": name,
                    "key": key,
                    "sha256": hashlib.sha256(raw).hexdigest(),
                    "size": len(raw),
                }
            )
            views_out.append({"view": view_no, "scale_status": status, "scale_source": source})
        pages_out.append({"index": page_index, "views": views_out})

    convert_job.payload = {
        "revision_id": str(revision_id),
        "params": {"pages": sorted(pages_views)},
        "cad_result": {
            "attempt": 1,
            "pages": pages_out,
            "artifacts": artifacts,
        },
    }
    session.add(convert_job)
    await session.commit()
    return convert_job


def test_confirmed_scale_factor_and_argv_scale_flags(monolith_tools: Path, tmp_path: Path) -> None:
    ok_chains = json.dumps(
        {
            "status": "dimension_checks_passed",
            "source": "dimension_chains",
            "mm_per_pdf_point_fitted": 35.3096,
        }
    ).encode("utf-8")
    ok_grid = json.dumps(
        {
            "status": "dimension_checks_passed",
            "source": "axis_grid",
            "mm_per_pdf_point_fitted": 70.5,
        }
    ).encode("utf-8")
    assert _confirmed_scale_factor(ok_chains) == pytest.approx(35.3096)
    assert _confirmed_scale_factor(ok_grid) == pytest.approx(70.5)
    for bad in (
        b"not json",
        json.dumps(
            {
                "status": "needs_review",
                "source": "dimension_chains",
                "mm_per_pdf_point_fitted": 35.3,
            }
        ).encode(),
        json.dumps(
            {
                "status": "dimension_checks_passed",
                "source": "printed_scale_only",
                "mm_per_pdf_point_fitted": 35.3,
            }
        ).encode(),
        json.dumps(
            {
                "status": "dimension_checks_passed",
                "source": "dimension_chains",
                "mm_per_pdf_point_fitted": True,
            }
        ).encode(),
        json.dumps(
            {
                "status": "dimension_checks_passed",
                "source": "dimension_chains",
                "mm_per_pdf_point_fitted": 0.0,
            }
        ).encode(),
    ):
        assert _confirmed_scale_factor(bad) is None

    settings = monolith_settings(monolith_tools, tmp_path)
    p1 = tmp_path / "p0001_scale.json"
    p3 = tmp_path / "p0003_scale.json"
    cmd = _argv(
        settings,
        source=tmp_path / "source.pdf",
        params=monolith_tools / "params" / "v1.json",
        out_dir=tmp_path / "out",
        pages=[1, 3],
        scale_files={3: p3, 1: p1},
    )
    assert ["--scale", f"1={p1}", "--scale", f"3={p3}"] == cmd[
        cmd.index("--scale") : cmd.index("--scale") + 4
    ]


@pytest.mark.parametrize("source", ["dimension_chains", "axis_grid"])
async def test_worker_passes_confirmed_scales_from_cad_pdf_convert(
    source: str,
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    monolith_tools: Path,
    tmp_path: Path,
) -> None:
    settings = monolith_settings(monolith_tools, tmp_path)
    ctx = make_context()
    async with build_api(ctx, settings=settings) as api:
        project_id, revision_id = await _upload(api, BROKEN_PDF)
        await _seed_convert_scales(
            db_session,
            fake_storage,
            workspace_id=ctx.tenant,
            project_id=uuid.UUID(project_id),
            revision_id=uuid.UUID(revision_id),
            pages_views={0: [(1, "dimension_checks_passed", source, 35.3096)]},
        )
        base = _base_url(project_id, revision_id)
        resp = await api.post(f"{base}/jobs", json={"page_indexes": [1]})
        assert resp.status_code == 202
        job = await _run_worker(db_session, fake_storage, settings, resp.json()["job_id"])
        assert job.status is JobStatus.SUCCEEDED, (job.error_code, job.error_message)

        captured = json.loads((monolith_tools / "args.json").read_text(encoding="utf-8"))
        assert "1" in captured["scales"]
        assert captured["scales"]["1"]["source"] == source
        assert captured["scales"]["1"]["mm_per_pdf_point_fitted"] == pytest.approx(35.3096)


async def test_worker_skips_unconfirmed_and_diverging_scales(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    monolith_tools: Path,
    tmp_path: Path,
) -> None:
    settings = monolith_settings(monolith_tools, tmp_path)
    ctx = make_context()
    async with build_api(ctx, settings=settings) as api:
        project_id, revision_id = await _upload(api, BROKEN_PDF)
        await _seed_convert_scales(
            db_session,
            fake_storage,
            workspace_id=ctx.tenant,
            project_id=uuid.UUID(project_id),
            revision_id=uuid.UUID(revision_id),
            pages_views={
                0: [
                    (1, "dimension_checks_passed", "dimension_chains", 35.0),
                    (2, "dimension_checks_passed", "dimension_chains", 40.0),
                ],
                1: [(1, "needs_review", "dimension_chains", 35.3)],
            },
        )
        base = _base_url(project_id, revision_id)
        resp = await api.post(f"{base}/jobs", json={})
        assert resp.status_code == 202
        job = await _run_worker(db_session, fake_storage, settings, resp.json()["job_id"])
        assert job.status is JobStatus.SUCCEEDED, (job.error_code, job.error_message)

        captured = json.loads((monolith_tools / "args.json").read_text(encoding="utf-8"))
        assert captured["scales"] == {}


@pytest.mark.parametrize("capability", [None, False, True])
@pytest.mark.parametrize(
    "mode", ["axes_only", "full", "ai_review", "apply_profile", "calibrate_profile"]
)
def test_axes_only_argv_requires_explicit_pin(
    monolith_tools: Path, tmp_path: Path, capability: bool | None, mode: MonolithStageMode
) -> None:
    settings = monolith_settings(monolith_tools, tmp_path)
    params = monolith_tools / "params" / "v1.json"
    _write_pins(tmp_path, params, supports_axes_only=capability)
    pin = cad_pins.load_generator_pin(settings, "cad_monolith")
    assert pin.supports_axes_only is (capability is True)
    pdf, out = tmp_path / "s.pdf", tmp_path / "out"
    cmd = _argv(
        settings,
        stage_mode=mode,
        supports_axes_only=pin.supports_axes_only,
        source=pdf,
        params=params,
        pages=[1, 3],
        out_dir=out,
        calibrate_dir=out if mode == "calibrate_profile" else None,
    )
    assert cmd == [
        sys.executable,
        "-I",
        str(monolith_tools / "run_monolith.py"),
        "--pdf",
        str(pdf),
        "--pages",
        "1",
        "3",
        *(["--axes-only"] if mode == "axes_only" and capability else []),
        "--params",
        str(params),
        "--calibrate" if mode == "calibrate_profile" else "--out",
        str(out),
    ]


@pytest.mark.parametrize("invalid", ["true", 1])
def test_axes_only_pin_rejects_non_boolean(
    monolith_tools: Path, tmp_path: Path, invalid: object
) -> None:
    settings = monolith_settings(monolith_tools, tmp_path)
    _write_pins(tmp_path, monolith_tools / "params" / "v1.json", supports_axes_only=invalid)
    with pytest.raises(DomainError, match="supports_axes_only"):
        cad_pins.load_generator_pin(settings, "cad_monolith")


def test_axes_only_page_selection_never_runs_whole_pdf_for_excluded_pages() -> None:
    excluded = SheetRegionContext(1, [], [], [], auto_plan=False)
    unknown = SheetRegionContext(2, [], [], [])
    assert _effective_pages(None, "axes_only", {}) is None
    assert _effective_pages(None, "axes_only", {2: unknown}) is None
    assert _effective_pages(None, "axes_only", {1: excluded, 2: unknown}) == [2]
    assert _effective_pages([1], "axes_only", {1: excluded}) == [1]
    with pytest.raises(CadError):
        _effective_pages(None, "axes_only", {1: excluded})


def test_argv_supports_profile_and_calibrate_mode(monolith_tools: Path, tmp_path: Path) -> None:
    settings = monolith_settings(monolith_tools, tmp_path)
    pdf = tmp_path / "source.pdf"
    params = monolith_tools / "params" / "v1.json"
    profile = tmp_path / "volume_profile.json"
    cal_dir = tmp_path / "cal"

    cmd_cal = _argv(
        settings,
        source=pdf,
        params=params,
        pages=[1, 2],
        scale_files={1: tmp_path / "s.json"},
        hints_file=tmp_path / "h.json",
        render_overlay_dir=tmp_path / "ov",
        calibrate_dir=cal_dir,
    )
    assert "--calibrate" in cmd_cal and str(cal_dir) in cmd_cal
    assert "--out" not in cmd_cal
    assert "--scale" not in cmd_cal
    assert "--hints" not in cmd_cal
    assert "--render-overlay" not in cmd_cal

    cmd_prof = _argv(
        settings,
        source=pdf,
        params=params,
        out_dir=tmp_path / "out",
        pages=[1],
        profile_file=profile,
    )
    assert "--profile" in cmd_prof and str(profile) in cmd_prof
    assert "--calibrate" not in cmd_prof


def test_axes_only_rejects_ai_review() -> None:
    job = Job(
        job_type=JobType.CAD_MONOLITH, payload={"stage_mode": "axes_only", "run_ai_review": True}
    )
    with pytest.raises(CadError) as failure:
        _requested_stage_mode(job)
    assert failure.value.code == ErrorCode.CAD_PARAMS_INVALID


def test_stage_mode_scale_axes_and_region_filter_helpers() -> None:
    assert _requested_stage_mode(Job(job_type=JobType.CAD_MONOLITH, payload={})) == "full"
    assert (
        _requested_stage_mode(Job(job_type=JobType.CAD_MONOLITH, payload={"run_ai_review": True}))
        == "ai_review"
    )
    assert (
        _requested_stage_mode(
            Job(job_type=JobType.CAD_MONOLITH, payload={"stage_mode": "calibrate_profile"})
        )
        == "calibrate_profile"
    )
    with pytest.raises(CadError):
        _requested_stage_mode(
            Job(job_type=JobType.CAD_MONOLITH, payload={"stage_mode": "unknown_stage"})
        )

    # MonolithScaleMeta понимает status="confirmed" + mm_per_pt и явный confirmed=True.
    from_engine = MonolithScaleMeta.model_validate(
        {
            "status": "confirmed",
            "mm_per_pt": 35.3,
            "source": "dimension_chains",
            "engine_status": "dimension_checks_passed",
        }
    )
    assert from_engine.confirmed is True
    assert from_engine.mm_per_pt == pytest.approx(35.3)
    unconf = MonolithScaleMeta.model_validate({"status": "unconfirmed", "mm_per_pt": None})
    assert unconf.confirmed is False

    axes_meta = MonolithAxesMeta(
        x_pt={"1": 100.0, "2": 300.0},
        y_pt={"А": 50.0},
        origin={"x_axis": "1", "y_axis": "А"},
        rotation_deg=90,
    )
    axes_read = cad_monolith._extract_axes_read(axes_meta)
    assert axes_read is not None
    assert axes_read.origin_x_axis == "1"
    assert axes_read.origin_y_axis == "А"
    assert axes_read.rotation_deg == 90

    page = MonolithPageFile(
        page=1,
        status="ok",
        sheet=MonolithSheetMeta(kind="vertical", mode="vector_hatch", title="План"),
        scale=from_engine,
        axes=axes_meta,
        elements=[
            MonolithElementFile(
                id="in_plan",
                **{"class": "wall"},
                area_m2=5.0,
                polygons_pt=[[[[200.0, 100.0], [300.0, 100.0], [300.0, 200.0], [200.0, 200.0]]]],
            ),
            MonolithElementFile(
                id="in_stamp",
                **{"class": "column"},
                area_m2=0.5,
                polygons_pt=[[[[850.0, 420.0], [950.0, 420.0], [950.0, 480.0], [850.0, 480.0]]]],
            ),
        ],
        diagnostics=MonolithDiagnosticsFile(page_size_pt=[1000.0, 500.0], rotation=0),
    )
    region_ctx = SheetRegionContext(
        page_number=1,
        plan_regions_norm=[[0.1, 0.1, 0.7, 0.8]],
        exclude_regions_norm=[[0.8, 0.8, 1.0, 1.0]],
        legend_notes=["Бетон В25"],
    )
    summary = _sheet_summary(page, CadMonolithSheetHints(), region_ctx=region_ctx)
    assert summary["scale_confirmed"] is True
    assert summary["axes"] == {"x": ["1", "2"], "y": ["А"]}
    assert summary["plan_regions_norm"] == [[0.1, 0.1, 0.7, 0.8]]
    assert summary["legend_notes"] == ["Бетон В25"]

    doc = MonolithPagesFile(generator_version="cad_monolith.v0.2", pages=[page])
    filtered_doc, notes = _apply_region_filters(doc, {1: region_ctx}, None)
    assert len(filtered_doc.pages[0].elements) == 1
    assert filtered_doc.pages[0].elements[0].id == "in_plan"
    assert notes is not None and any("отсечено" in n for n in notes[1])


async def test_auto_masks_line_view_without_region_reaches_floor_control(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    monolith_tools: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from sqlalchemy import text

    from tests.test_cad_fresh_masks import _control_grid, _fresh

    await db_session.execute(text("CREATE EXTENSION IF NOT EXISTS postgis"))
    settings = monolith_settings(monolith_tools, tmp_path).model_copy(
        update={"cad_generators_root": str(monolith_tools.parent)}
    )
    _write_pins(
        tmp_path,
        monolith_tools / "params" / "v1.json",
        supports_axes_only=True,
        supports_plan_regions=True,
    )
    script = tmp_path / "line.py"
    adapter = """
import hashlib, json, pathlib, sys
def path(flag):
    return pathlib.Path(sys.argv[sys.argv.index(flag)+1])
assert '--axes' not in sys.argv and str(path('--line-pages')) == '1'
assert path('--line-scales').name == 'axis_scales'
masks = [b for a, b in zip(sys.argv, sys.argv[1:]) if a == '--neighbour-masks']
seen = [hashlib.sha256(pathlib.Path(m).read_bytes()).hexdigest() for m in masks]
pathlib.Path(__file__).with_name('neighbours.json').write_text(json.dumps(seen))
data = json.loads(path('--masks').read_bytes())
data['pages'][0] = page
data['source'] = {'pdf_sha256': hashlib.sha256(path('--pdf').read_bytes()).hexdigest()}
params = json.loads(path('--params').read_bytes())
canonical = json.dumps(params, sort_keys=True, ensure_ascii=False, separators=(',',':'))
data['params'] = {'sha256': hashlib.sha256(canonical.encode()).hexdigest()}
path('--out').write_text(json.dumps(data))
"""

    def install(
        first: int, count: int, right: float = 0.9, *, move: float = 0, scale: float = 100
    ) -> None:
        source = _fresh(1, first, count)
        _control_grid(source)
        assert source.scale
        source.scale.mm_per_pt = source.diagnostics.view_scales["1.8"].mm_per_pt = scale
        source.elements[0].polygons_pt[0][0][1][0] += move
        source.diagnostics.region_candidates[0].bounds_norm[2] = right
        page = source.model_dump(by_alias=True)
        page["totals"] = {e["class"]: {"n": 1} for e in page["elements"]}
        original = {
            **page,
            "elements": [{**e, "details": {}} for e in page["elements"]],
            "diagnostics": {"rotation": 0, "page_size_pt": [140, 120]},
        }
        for record in (original, page):
            record["elements"].append(
                {
                    "id": "stair",
                    "class": "stairs",
                    "details": {} if record is original else {"roi": 1},
                    "polygons_pt": [[[[50, 20], [60, 20], [60, 40], [50, 40], [50, 20]]]],
                }
            )
        page["diagnostics"]["opening_reviews"] = [
            {
                "kind": "stairs",
                "stair_hold": "count",
                "strong_sides": 0,
                "witnesses": 2,
                "ring_pt": [[50, 20], [74, 20], [74, 40], [50, 40], [50, 20]],
            }
        ]
        (monolith_tools / "run_monolith.py").write_text(
            STUB.replace("if args.pages:", f"pages[0] = {original!r}\nif args.pages:"),
            encoding="utf-8",
        )
        script.write_text(f"page = {page!r}\n" + adapter, encoding="utf-8")

    install(2, 3)
    monkeypatch.setattr(monolith_handler, "_VIEW_MASKS_SCRIPT", script)
    async with build_api(make_context(), settings=settings) as api:
        project, revision = await _upload(api, BROKEN_PDF)
        base = _base_url(project, revision)
        with monkeypatch.context() as legacy:
            legacy.setattr(monolith_handler, "_line_pages", lambda *_: {})
            legacy.setattr(cad_pins, "generators_root", lambda _: None)
            queued = await api.post(f"{base}/jobs", json={"stage_mode": "auto_masks"})
            old = await _run_worker(db_session, fake_storage, settings, queued.json()["job_id"])
        assert old.status is JobStatus.SUCCEEDED, old.error_message
        before = (await api.get(f"{base}/sheets/1/masks")).json()
        assert not before["region_grids"]
        first_sheet = (await api.get(f"{base}/sheets")).json()["sheets"][0]
        edit = await api.patch(
            f"{base}/sheets/1",
            json={
                "mask_status": "needs_review",
                "qa_notes": ["Проверить отверстие"],
                "expected_updated_at": first_sheet["updated_at"],
            },
        )
        assert edit.is_success
        frame = {
            "snapshot_id": str(old.id),
            "bbox_norm": [0.1, 0.2, 0.5, 0.6],
            "comment": "Нет отверстия у оси А",
            "edge_ids": ["1:10:0:1"],
        }
        comment = {
            "mask_status": "needs_review",
            "expected_updated_at": edit.json()["updated_at"],
            "add_frame": frame,
        }
        answer = {"snapshot_id": str(old.id), "question": "step:0", "expected_version": 0}
        check = {
            "mask_status": "needs_review",
            "expected_updated_at": edit.json()["updated_at"],
            "guide_answer": answer,
        }
        url = f"{base}/sheets/1"
        assert (await api.patch(url, json={**check, "mask_status": "approved"})).status_code == 422
        stale = {**answer, "snapshot_id": str(uuid.uuid4())}
        assert (await api.patch(url, json={**check, "guide_answer": stale})).status_code == 409
        saved = await api.patch(url, json=check)
        assert saved.is_success, saved.text
        actual = (await api.get(f"{base}/sheets")).json()["sheets"][0]
        assert actual["updated_at"] == check["expected_updated_at"]
        assert actual["qa_notes"] == edit.json()["qa_notes"]
        assert actual["guide_progress"] == {
            "snapshot_id": str(old.id),
            "version": 1,
            "answers": {"step:0": 0},
        }
        assert (await api.patch(url, json=check)).status_code == 409
        flagged = {**answer, "question": "mask:1", "expected_version": 1}
        marked = await api.patch(url, json={**comment, "guide_answer": flagged})
        assert marked.is_success, marked.text
        assert marked.json()["guide_progress"]["answers"] == {"step:0": 0, "mask:1": 1}
        assert (await api.patch(f"{base}/sheets/1", json=comment)).status_code == 409
        queued = await api.post(
            f"{base}/jobs", json={"stage_mode": "auto_masks", "previous_job_id": str(old.id)}
        )
        await _queued_before_replacement(db_session, queued.json()["job_id"], [1])
        job = await _run_worker(db_session, fake_storage, settings, queued.json()["job_id"])
        assert job.status is JobStatus.SUCCEEDED, job.error_message
        result = cad_service.result_of(job)
        assert result["polygons_sha256"] == cad_service.result_of(old)["polygons_sha256"]
        assert result["binding_sha256"]["1"] != result["polygons_sha256"]["1"]
        updated = (await api.get(f"{base}/sheets")).json()["sheets"][0]
        assert updated["mask_status"] == "needs_review"
        assert "Проверить отверстие" in updated["qa_notes"]
        assert updated["guide_progress"] is None
        assert updated["review_frames"] == [{**frame, "resolved": False}]
        comment["expected_updated_at"] = updated["updated_at"]
        assert (await api.patch(f"{base}/sheets/1", json=comment)).status_code == 409
        assert result["line_view_pages"] == [1] and "region_axis_pages" not in result
        masks = (await api.get(f"{base}/sheets/1/masks")).json()
        assert masks["region_grids"][0]["mm_per_pt"] == 100
        assert updated["counts"]["shaft_review"] == 1
        assert len(masks["elements"]) == len(before["elements"]) + 1
        extra = masks["elements"][-1]
        assert extra["element_class"] == "shaft_review" and extra["area_m2"] is None
        assert extra["details"]["accepted"] is False
        assert extra["details"]["opening_review"] == "stairs"
        assert extra["details"]["stair_hold"] == "count"
        overlay_key = next(k for k in fake_storage.objects if k.endswith(".openings.json"))
        raw_overlay = fake_storage.objects[overlay_key]
        fake_storage.objects[overlay_key] += b" "
        assert (await api.get(f"{base}/sheets/1/masks")).status_code == 409
        fake_storage.objects[overlay_key] = raw_overlay
        url = f"/api/v1/projects/{project}/cad/building3d/masks"
        preview = (await api.get(url)).json()["preview"]
        assert preview and not preview["accepted"]
        assert [f["vertical_top_mm"] for f in preview["floors"]] == [8800, 11800, None]
        control = await api.get(
            f"{url}/control?revision_id={revision}&inputs_sha256={preview['inputs_sha256']}"
            f"&publication_id={job.id}&grid=8&floor=2&direction=above"
        )
        assert control.status_code == 200, control.text
        slab = next(layer for layer in control.json()["layers"] if layer["kind"] == "slab")
        shell, hole = slab["polygons_norm"][0]
        assert any(p == pytest.approx([10 / 140, 10 / 120]) for p in shell)
        assert any(p == pytest.approx([20 / 140, 20 / 120]) for p in hole)

        # Повторный запуск не должен заменить уже перенесённую рамку другой.
        install(2, 3, 0.92)
        refresh = {"stage_mode": "auto_masks", "previous_job_id": str(job.id)}
        queued = await api.post(f"{base}/jobs", json=refresh)
        await _queued_before_replacement(db_session, queued.json()["job_id"], [1])
        failed = await _run_worker(db_session, fake_storage, settings, queued.json()["job_id"])
        assert failed.status is JobStatus.FAILED and "контуры или привязка" in (
            failed.error_message or ""
        )
        assert (await api.get(f"{base}/sheets/1/masks")).json() == masks
        key = next(k for k in fake_storage.objects if k.endswith(".binding.json"))
        raw = fake_storage.objects[key]
        fake_storage.objects[key] = raw + b" "
        assert (await api.get(f"{base}/sheets/1/masks")).status_code == 409
        install(2, 3)
        queued = await api.post(f"{base}/jobs", json=refresh)
        await _queued_before_replacement(db_session, queued.json()["job_id"], [1])
        failed = await _run_worker(db_session, fake_storage, settings, queued.json()["job_id"])
        assert failed.status is JobStatus.FAILED
        fake_storage.objects[key] = raw
        assert (await api.get(f"{base}/sheets/1/masks")).json() == masks
        fake_storage.objects[overlay_key] += b" "
        queued = await api.post(f"{base}/jobs", json=refresh)
        await _queued_before_replacement(db_session, queued.json()["job_id"], [1])
        failed = await _run_worker(db_session, fake_storage, settings, queued.json()["job_id"])
        assert failed.status is JobStatus.FAILED and "знаки проёмов" in (failed.error_message or "")
        fake_storage.objects[overlay_key] = raw_overlay
        assert (await api.get(f"{base}/sheets/1/masks")).json() == masks
        original_key = key.removesuffix(".binding.json")
        original_raw = fake_storage.objects[original_key]
        for move, scale, corrupt in [(1, 100, False), (0, 101, False), (0, 100, True)]:
            install(2, 3, move=move, scale=scale)
            if corrupt:
                fake_storage.objects[original_key] += b" "
                assert (await api.get(f"{base}/sheets/1/masks")).status_code == 409
            queued = await api.post(f"{base}/jobs", json=refresh)
            await _queued_before_replacement(db_session, queued.json()["job_id"], [1])
            failed = await _run_worker(db_session, fake_storage, settings, queued.json()["job_id"])
            assert failed.status is JobStatus.FAILED
            fake_storage.objects[original_key] = original_raw
            assert (await api.get(f"{base}/sheets/1/masks")).json() == masks

        # Второй том имеет тот же номер листа и собственный PDF.
        install(5, 1)
        upload = await api.post(
            f"/api/v1/projects/{project}/uploads",
            files={"file": ("Другой.pdf", BROKEN_PDF + b"\n", "application/pdf")},
        )
        second = upload.json()["revision"]["id"]
        queued = await api.post(
            f"{_base_url(project, second)}/jobs", json={"stage_mode": "auto_masks"}
        )
        other = await _run_worker(db_session, fake_storage, settings, queued.json()["job_id"])
        assert other.status is JobStatus.SUCCEEDED, other.error_message
        # Второй том получил опубликованные маски первого; первому соседей ещё не было.
        assert result["neighbour_masks"] == []
        first_sha = result["monolith_pages_sha256"]
        assert json.loads((tmp_path / "neighbours.json").read_bytes()) == [first_sha]
        assert cad_service.result_of(other)["neighbour_masks"] == [
            {"revision_id": revision, "job_id": str(job.id), "sha256": first_sha}
        ]
        response = (await api.get(url)).json()
        assert not response["assembly_holds"]
        (assembly,) = response["assemblies"]
        assert [f["vertical_top_mm"] for f in assembly["levels"]] == [8800, 11800, 14800, None]
        assert {v["revision_id"] for v in assembly["views"].values()} == {revision, second}
        assert {v["view"] for v in assembly["views"].values()} == {"1.1"}
        for v in assembly["views"].values():
            assert v["pdf_turn"] == -90
            x, y = v["geometry"]["slabs_m"][0][0][0]
            assert (x, y) == pytest.approx((11, -1))

        # Отказ до сравнения сеток не должен выглядеть как успешная сборка.
        key = cad_service.artifact_storage_key(
            uuid.UUID(second), other.id, other.attempt, cad_monolith.MONOLITH_PAGES_JSON
        )
        fake_storage.objects[key] += b" "
        incomplete = (await api.get(url)).json()
        assert not incomplete["assemblies"]
        assert "контуры одного из томов" in incomplete["assembly_holds"]["8"]
        assert incomplete["preview"]["revision_id"] == revision
        assert len(incomplete["sources"]) == 2


@pytest.mark.parametrize(
    "mode",
    [
        "no_region",
        "local",
        "fallback",
        "wrong_grid",
        "wrong_pdf",
        "unnamed",
        "directed",
        "wrong_roi",
        "mixed",
    ],
)
async def test_auto_masks_volume_to_building(
    mode: str,
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    monolith_tools: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = monolith_settings(monolith_tools, tmp_path)
    with_region = mode != "no_region"
    if with_region:
        settings = settings.model_copy(update={"cad_generators_root": str(monolith_tools.parent)})
        if mode == "unnamed":
            (monolith_tools / "run_monolith.py").write_text(
                STUB.replace('"building_axes": {"1": grid}', '"building_axes": {}'),
                encoding="utf-8",
            )
        if mode in ("directed", "wrong_roi"):
            (monolith_tools / "run_monolith.py").write_text(
                STUB.replace(
                    '"axes": grid, "building_axes": {"1": grid}',
                    '"axes": None, "building_axes": {}, "reason": "no_grid"',
                ),
                encoding="utf-8",
            )
        # Имитация изолированного CAD-процесса без PDF-библиотек в API.
        script = tmp_path / "views.py"
        script.write_text(
            f"mode = {mode!r}\n"
            + """
import hashlib, json, pathlib, sys
def path(flag):
    return pathlib.Path(sys.argv[sys.argv.index(flag)+1])
assert sys.flags.isolated
assert "--accept-supported-edges" in sys.argv
data = json.loads(path("--masks").read_bytes())
data["source"] = {"pdf_sha256": hashlib.sha256(path("--pdf").read_bytes()).hexdigest()}
params = json.loads(path("--params").read_bytes())
canonical = json.dumps(params, sort_keys=True, ensure_ascii=False, separators=(",",":"))
data["params"] = {"sha256": hashlib.sha256(canonical.encode()).hexdigest()}
if mode == "wrong_pdf":
    data["source"]["pdf_sha256"] = "0"*64
assert json.loads(path("--exclusions").read_bytes()) == {"1":[]}
assert json.loads(path("--profile").read_bytes())["schema"] == "cad_monolith.volume_profile.v1"
page, = data["pages"]
local, = json.loads(path("--axes").read_bytes())["pages"]
if mode == "fallback":
    page["diagnostics"]["view_fallback"] = "scale_conflict"
else:
    page["diagnostics"] = local["diagnostics"]
    page["axes"] = local["diagnostics"]["region_candidates"][0]["axes"]
    page["scale"] = {"source":"axis_grid","status":"confirmed","mm_per_pt":35.28,
                     "engine_status":"dimension_checks_passed"}
    key = "1.2" if mode == "wrong_grid" else "1.1"
    if mode == "unnamed":
        key = "1"
    if mode in ("directed", "wrong_roi"):
        page["axes"] = None
        page["elements"] = [e for e in page["elements"] if e["polygons_pt"]]
        page["diagnostics"]["directed_roi"] = 1 if mode == "directed" else 2
        page["scale"]["source"] = "dimension_chains"
        key = "1"
    page["diagnostics"]["view_scales"] = {key:dict(page["scale"], dimensions=[1,2])}
    if mode in ("local", "mixed"):
        page["sheet"]["mode"] = "mixed" if mode == "mixed" else "revit_raster_tiles"
        page["diagnostics"]["raster_stairs"] = [{"roi":1,"bounds_pt":[30,40,55,72]}]
        page["diagnostics"]["axis_spans"] = [
            {"roi":1,"label":"1","start":[100/1190.55,0.1],"end":[100/1190.55,0.7],"paired":True}
        ]
    page["elements"][0]["id"] = "local-wall"
    page["elements"][0]["details"]["roi"] = 1
path("--out").write_text(json.dumps(data),encoding="utf-8")
""",
            encoding="utf-8",
        )
        monkeypatch.setattr(monolith_handler, "_VIEW_MASKS_SCRIPT", script)
    _write_pins(
        tmp_path,
        monolith_tools / "params" / "v1.json",
        supports_axes_only=True,
        supports_plan_regions=True,
    )
    monkeypatch.setattr(monolith_ai_calibrate, "run_monolith_ai_calibrate", None)
    async with build_api(make_context(), settings=settings) as api:
        project_id, revision_id = await _upload(api, BROKEN_PDF)
        base = _base_url(project_id, revision_id)
        if with_region:
            sheet = Sheet(revision_id=uuid.UUID(revision_id), page_index=0)
            db_session.add(sheet)
            await db_session.flush()
            db_session.add(
                Region(
                    sheet_id=sheet.id,
                    external_block_id="plan",
                    ordinal=1,
                    block_type="image",
                    shape_type=RegionShape.RECTANGLE,
                    coords_norm=[0.0, 0.0, 0.8, 0.8],
                    raw_content_md="План стен",
                    legacy_metadata={"type": "план"},
                )
            )
            await db_session.commit()
        request = {"stage_mode": "auto_masks"}
        invalid = await api.post(f"{base}/jobs", json={**request, "page_indexes": [1]})
        assert invalid.status_code == 422
        if not with_region:
            # Незамкнутый периметр не даёт 3D. Не публиковать пустой комплект
            # и не блокировать повторную попытку с корректным результатом.
            failed = await api.post(f"{base}/jobs", json=request)
            job = await _run_worker(db_session, fake_storage, settings, failed.json()["job_id"])
            assert job.status is JobStatus.FAILED
            assert not (await api.get(f"{base}/sheets")).json()["sheets"]
        _set_mode(monolith_tools, "closed")
        response = await api.post(f"{base}/jobs", json=request)
        assert response.status_code == 202, response.text
        assert (await api.post(f"{base}/jobs", json={"force": True})).status_code == 409
        job = await _run_worker(db_session, fake_storage, settings, response.json()["job_id"])
        if mode in ("wrong_grid", "wrong_pdf", "wrong_roi"):
            assert job.status is JobStatus.FAILED
            assert not (await api.get(f"{base}/sheets")).json()["sheets"]
            return
        assert job.status is JobStatus.SUCCEEDED, job.error_message
        result = cad_service.result_of(job)
        assert result["model_pages"] == [1]
        assert ("view_masks" in result["timings_ms"]) == with_region
        assert result["timings_ms"]["worker_total"] >= result["timings_ms"]["generator"] >= 0
        assert result["profile"]["source"] == "auto_probe"
        assert result["processed_pages"] == ([1] if with_region else [1, 2])
        building = await api.get(f"/api/v1/projects/{project_id}/cad/building3d/masks")
        assert building.status_code == 200, building.text
        assert building.json()["preview"] is None
        (source,) = building.json()["sources"]
        assert source["job_id"] == str(job.id)
        sheets = source["sheets"]
        assert sheets[0]["has_mask_3d"] and sheets[0]["mask_status"] == "needs_review"
        if mode in ("local", "mixed"):
            assert sheets[0]["building_keys"] == ["1"]
        elif mode in ("unnamed", "directed"):
            assert sheets[0]["building_keys"] == []
        if not with_region:
            assert not sheets[1]["has_mask_3d"] and not sheets[1]["has_masks"]
            assert any("нет конструкций" in note for note in sheets[1]["qa_notes"])
        masks = (await api.get(f"{base}/sheets/1/masks")).json()
        assert masks["elements"][0]["details"]["view"] == "1.1"
        assert bool(masks["region_grids"]) == with_region
        artifact = next(a for a in result["artifacts"] if a["name"] == "monolith_pages.json")
        raw = fake_storage.objects[artifact["key"]]
        assert hashlib.sha256(raw).hexdigest() == result["monolith_pages_sha256"]
        row = json.loads(raw)["pages"][0]
        assert row["elements"][0]["details"] == masks["elements"][0]["details"]
        if mode in ("local", "mixed"):
            # Первая сборка без защищённых листов тоже сохраняет слой проверки.
            assert masks["axis_spans"] == row["diagnostics"]["axis_spans"]
            stair = masks["elements"][-1]
            assert stair["element_class"] == "stair_review"
            assert stair["details"]["accepted"] is False
            assert stair["area_m2"] is None
            assert stair["polygons_pt"][0][0][2] == [55, 72]
            assert [e["id"] for e in masks["elements"][:-1]] == [
                e["id"] for e in row["elements"] if e["polygons_pt"]
            ]
            span_key = next(k for k in fake_storage.objects if k.endswith(".review.json"))
            span_bytes = fake_storage.objects[span_key]
            assert hashlib.sha256(span_bytes).hexdigest() == result["plan_reviews_sha256"]["1"]
            fake_storage.objects[span_key] = span_bytes + b" "
            assert (await api.get(f"{base}/sheets/1/masks")).status_code == 409
            refresh = await api.post(
                f"{base}/jobs", json={**request, "previous_job_id": str(job.id)}
            )
            assert refresh.status_code == 202
            await _queued_before_replacement(db_session, refresh.json()["job_id"])
            blocked = await _run_worker(
                db_session, fake_storage, settings, refresh.json()["job_id"]
            )
            assert blocked.status is JobStatus.FAILED
            assert "слой сверки" in (blocked.error_message or "")
            fake_storage.objects[span_key] = span_bytes
        else:
            assert masks["axis_spans"] == []
            # Задание без слоя проверки читается по-прежнему.
            assert "plan_reviews_sha256" not in result
            assert all(e["element_class"] != "stair_review" for e in masks["elements"])
        estimate_url = f"{base}/slab-estimate?job_id={job.id}"
        estimate = await api.get(estimate_url)
        assert estimate.status_code == 200, estimate.text
        assert estimate.json()["subtotal_m3"] is None
        assert "1" in estimate.json()["excluded"]
        # Маски без сведений об отметках и толщинах: объём не посчитан, а не ноль.
        volumes = estimate.json()["sheet_volumes"]
        assert volumes["masks_sha256"] == result["monolith_pages_sha256"]
        assert (volumes["rows"], volumes["total_m3"], volumes["accepted"]) == ([], None, False)
        assert 1 in {gap["page"] for gap in volumes["not_counted"]}
        if mode == "directed":
            fake_storage.objects[artifact["key"]] = raw + b" "
            assert (await api.get(estimate_url)).status_code == 409
            fake_storage.objects[artifact["key"]] = raw
        if mode == "directed":
            assert not result["axes_pages"] and result["scaled_pages"] == [1]
            assert not sheets[0]["has_axes"]
            assert masks["region_grids"][0]["axes"] is None
            assert masks["region_grids"][0]["scale_source"] == "dimension_chains"
            assert any("в двух направлениях" in note for note in sheets[0]["qa_notes"])
        if mode in ("local", "mixed", "unnamed", "directed"):
            assert masks["elements"][0]["id"] == "local-wall"
            assert masks["region_grids"][0]["mm_per_pt"] == 35.28
            grid_key = "1.1" if mode in ("local", "mixed") else "1"
            assert row["diagnostics"]["view_scales"][grid_key]["dimensions"] == [1, 2]
        if mode == "fallback":
            assert masks["elements"][0]["id"] == "p1_w1"
            assert masks["region_grids"][0]["mm_per_pt"] is None
            assert any("противоречат масштабу" in note for note in sheets[0]["qa_notes"])
        assert (await api.post(f"{base}/jobs", json={"force": True})).status_code == 409
        if with_region:
            return

        url = f"/api/v1/projects/{project_id}/cad/building3d/masks"
        refresh = {**request, "previous_job_id": str(job.id)}
        assert (await api.post(f"{base}/jobs", json=request)).status_code == 409
        _set_mode(monolith_tools, "changed_closed")
        queued = await api.post(f"{base}/jobs", json=refresh)
        assert queued.status_code == 202
        assert (await api.post(f"{base}/jobs", json=refresh)).status_code == 409
        assert (await api.get(url)).json()["sources"] == [source]
        assert (await api.get(estimate_url)).json() == estimate.json()
        await _queued_before_replacement(db_session, queued.json()["job_id"])
        changed = await _run_worker(db_session, fake_storage, settings, queued.json()["job_id"])
        assert changed.status is JobStatus.FAILED
        assert "контуры или привязка" in (changed.error_message or "")
        assert (await api.get(url)).json()["sources"] == [source]
        assert (await api.post(f"{base}/jobs", json={"force": True})).status_code == 409

        _set_mode(monolith_tools, "extended")
        queued = await api.post(f"{base}/jobs", json=refresh)
        edit = await api.patch(
            f"{base}/sheets/1",
            json={
                "mask_status": "needs_review",
                "expected_updated_at": sheets[0]["updated_at"],
                "qa_notes": ["Проверить узел"],
            },
        )
        assert edit.status_code == 200
        conflict = await _run_worker(db_session, fake_storage, settings, queued.json()["job_id"])
        assert conflict.status is JobStatus.FAILED
        assert (await api.get(f"{base}/sheets")).json()["published_job_id"] == str(job.id)
        queued = await api.post(f"{base}/jobs", json=refresh)
        updated = await _run_worker(db_session, fake_storage, settings, queued.json()["job_id"])
        assert updated.status is JobStatus.SUCCEEDED, updated.error_message
        (new_source,) = (await api.get(url)).json()["sources"]
        assert new_source["job_id"] == str(updated.id)
        assert (await api.get(estimate_url)).status_code == 409
        assert all(row["has_mask_3d"] for row in new_source["sheets"])
        assert "Проверить узел" in new_source["sheets"][0]["qa_notes"]
        assert (await api.post(f"{base}/jobs", json=refresh)).status_code == 409


@pytest.mark.parametrize("mode", ["divided", "divided_gap"])
async def test_frame_with_two_plans_is_published_as_two_views(
    mode: str,
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    monolith_tools: Path,
    tmp_path: Path,
) -> None:
    settings = monolith_settings(monolith_tools, tmp_path)
    _write_pins(
        tmp_path,
        monolith_tools / "params" / "v1.json",
        supports_axes_only=True,
        supports_plan_regions=True,
    )
    _set_mode(monolith_tools, mode)
    async with build_api(make_context(), settings=settings) as api:
        project_id, revision_id = await _upload(api, BROKEN_PDF)
        base = _base_url(project_id, revision_id)
        sheet = Sheet(revision_id=uuid.UUID(revision_id), page_index=0)
        db_session.add(sheet)
        await db_session.flush()
        db_session.add(
            Region(
                sheet_id=sheet.id,
                external_block_id="plan",
                ordinal=1,
                block_type="image",
                shape_type=RegionShape.RECTANGLE,
                coords_norm=[0.0, 0.0, 0.8, 0.8],
                raw_content_md="Планы фундамента и стен",
                legacy_metadata={"type": "план"},
            )
        )
        await db_session.commit()
        queued = await api.post(f"{base}/jobs", json={"stage_mode": "axes_only"})
        assert queued.status_code == 202, queued.text
        job = await _run_worker(db_session, fake_storage, settings, queued.json()["job_id"])
        if mode == "divided_gap":
            assert job.status is JobStatus.FAILED
            assert "осей не соответствует видам" in (job.error_message or "")
            return
        assert job.status is JobStatus.SUCCEEDED, job.error_message
        result = cad_service.result_of(job)
        assert result["region_views"] == 2 and result["region_supported_pages"] == [1]
        masks = (await api.get(f"{base}/sheets/1/masks")).json()
        assert masks["plan_regions_norm"] == [[0.0, 0.0, 0.4, 0.8], [0.4, 0.0, 0.8, 0.8]]
        assert [grid["roi"] for grid in masks["region_grids"]] == [1, 2]


@pytest.mark.parametrize("native_regions", [False, True])
async def test_four_stage_pipeline_axes_calibrate_apply_and_region_filter(
    native_regions: bool,
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    monolith_tools: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = monolith_settings(monolith_tools, tmp_path)
    if native_regions:
        _write_pins(
            tmp_path,
            monolith_tools / "params" / "v1.json",
            supports_axes_only=True,
            supports_plan_regions=True,
        )
    ctx = make_context()
    async with build_api(ctx, settings=settings) as api:
        project_id, revision_id = await _upload(api, BROKEN_PDF)
        rev_uuid = uuid.UUID(revision_id)
        proj_uuid = uuid.UUID(project_id)
        base = _base_url(project_id, revision_id)

        # Этап 0: распознанный лист 1 с рамкой плана (страница 1) и штампом.
        sheet0 = Sheet(revision_id=rev_uuid, page_index=0)
        db_session.add(sheet0)
        await db_session.flush()
        db_session.add_all(
            [
                Region(
                    sheet_id=sheet0.id,
                    external_block_id="plan_1",
                    ordinal=1,
                    block_type="image",
                    shape_type=RegionShape.RECTANGLE,
                    coords_norm=[0.0, 0.0, 0.70, 0.75],
                    raw_content_md="План вертикальных конструкций",
                    legacy_metadata={"type": "план"},
                ),
                Region(
                    sheet_id=sheet0.id,
                    external_block_id="stamp_1",
                    ordinal=2,
                    block_type="stamp",
                    shape_type=RegionShape.RECTANGLE,
                    coords_norm=[0.75, 0.80, 1.0, 1.0],
                    raw_content_md="Штамп",
                    legacy_metadata={},
                ),
            ]
        )
        await db_session.commit()

        await _seed_convert_scales(
            db_session,
            fake_storage,
            workspace_id=ctx.tenant,
            project_id=proj_uuid,
            revision_id=rev_uuid,
            pages_views={0: [(1, "dimension_checks_passed", "dimension_chains", 35.3096)]},
        )

        # Этап 1: axes_only (pages=None -> распознавание сужает до [1]).
        r1 = await api.post(f"{base}/jobs", json={"stage_mode": "axes_only"})
        assert r1.status_code == 202, r1.text
        assert r1.json()["stage_mode"] == "axes_only"
        job1 = await _run_worker(db_session, fake_storage, settings, r1.json()["job_id"])
        assert job1.status is JobStatus.SUCCEEDED, (job1.error_code, job1.error_message)
        axes_result = cad_service.result_of(job1)
        assert axes_result["axes_execution"] == ("native" if native_regions else "legacy_full")
        if native_regions:
            assert axes_result["region_axis_pages"] == axes_result["region_supported_pages"] == [1]
            assert axes_result["region_views"] == 1
            artifact = axes_result["artifacts"][-1]
            assert artifact["name"] == "monolith_region_axes.json"
            assert artifact["sha256"] == axes_result["region_axes_sha256"]
        else:
            assert "region_axes_sha256" not in axes_result
        assert axes_result["counts"] == {"pages": 1, "with_masks": 0, "elements": 0}
        assert json.loads((monolith_tools / "args.json").read_text())["pages"] == ["1"]

        after_axes = (await api.get(f"{base}/sheets")).json()
        assert after_axes["total_sheets"] == 1
        s1 = after_axes["sheets"][0]
        assert s1["mask_status"] == "pending"
        assert s1["has_masks"] is False
        assert s1["has_axes"] is True
        assert s1["scale_confirmed"] is True
        assert s1["has_plan_region"] is True

        masks_axes = (await api.get(f"{base}/sheets/1/masks")).json()
        assert masks_axes["elements"] == []
        assert masks_axes["axes"]["x_pt"] == {"1": 100.0, "2": 400.0}
        assert masks_axes["axes"]["origin_x_axis"] == "1"
        assert masks_axes["scale_confirmed"] is True
        assert masks_axes["plan_regions_norm"] == [[0.0, 0.0, 0.70, 0.75]]
        if native_regions:
            (grid,) = masks_axes["region_grids"]
            assert (grid["roi"], grid["building"], grid["warnings"]) == (1, "1", [])
            assert grid["axes"]["x_pt"] == masks_axes["axes"]["x_pt"]
            assert not grid["axes"]["x_mm"]
        else:
            assert masks_axes["region_grids"] == []

        # Этап 2: calibrate_profile с моком ИИ-калибровщика -> ai_calibrated профиль + маски.
        async def fake_calibrate(*args: object, **kwargs: object) -> dict[str, Any]:
            _ = (args, kwargs)
            return {
                "schema": monolith_ai_calibrate.VOLUME_PROFILE_SCHEMA,
                "name": "kr_ai_vol",
                "source": "ai_calibrated",
                "overrides": {"axis_letters": "АБВГ", "hatch_pen_max": 0.3},
                "hints": {"hatch_target_angle_deg": 45.0},
            }

        monkeypatch.setattr(monolith_ai_calibrate, "run_monolith_ai_calibrate", fake_calibrate)
        r2 = await api.post(f"{base}/jobs", json={"stage_mode": "calibrate_profile"})
        assert r2.status_code == 202, r2.text
        job2 = await _run_worker(db_session, fake_storage, settings, r2.json()["job_id"])
        assert job2.status is JobStatus.SUCCEEDED, (job2.error_code, job2.error_message)

        captured2 = json.loads((monolith_tools / "args.json").read_text())
        assert captured2["profile"]["source"] == "ai_calibrated"
        assert captured2["profile"]["name"] == "kr_ai_vol"

        after_cal = (await api.get(f"{base}/sheets")).json()
        assert after_cal["active_profile"] is not None
        assert after_cal["active_profile"]["name"] == "kr_ai_vol"
        assert after_cal["active_profile"]["source"] == "ai_calibrated"
        assert after_cal["active_profile"]["overridden_keys"] == ["axis_letters", "hatch_pen_max"]
        assert after_cal["sheets"][0]["mask_status"] == "ready"
        assert after_cal["sheets"][0]["has_masks"] is True
        calibrated = (await api.get(f"{base}/sheets/1/masks")).json()
        assert calibrated["region_grids"] == masks_axes["region_grids"]

        # Повторный axes_only НЕ затирает готовые маски, но обогащает JSON осями и ROI!
        r_axes_again = await api.post(f"{base}/jobs", json={"stage_mode": "axes_only"})
        assert r_axes_again.status_code == 202
        job_axes2 = await _run_worker(
            db_session, fake_storage, settings, r_axes_again.json()["job_id"]
        )
        assert job_axes2.status is JobStatus.SUCCEEDED
        still_ready = (await api.get(f"{base}/sheets")).json()
        assert still_ready["sheets"][0]["mask_status"] == "ready"
        assert still_ready["sheets"][0]["counts"] == {"wall": 1}
        enriched_masks = (await api.get(f"{base}/sheets/1/masks")).json()
        assert len(enriched_masks["elements"]) == 1
        assert enriched_masks["axes"]["x_pt"] == {"1": 100.0, "2": 400.0}
        assert enriched_masks["plan_regions_norm"] == [[0.0, 0.0, 0.70, 0.75]]

        # apply_profile подхватывает сохранённый volume_profile.json из MinIO.
        r3 = await api.post(f"{base}/jobs", json={"stage_mode": "apply_profile"})
        assert r3.status_code == 202
        job3 = await _run_worker(db_session, fake_storage, settings, r3.json()["job_id"])
        assert job3.status is JobStatus.SUCCEEDED
        captured3 = json.loads((monolith_tools / "args.json").read_text())
        assert captured3["profile"]["name"] == "kr_ai_vol"

        # До приёмки всех листов этап 4 заморожен.
        assert still_ready["pipeline_stages"]["reconciliation_frozen"] is True
        assert still_ready["pipeline_stages"]["stages"][3]["status"] == "frozen"

        # Приёмка всех листов разблокирует reconciliation_unlocked (этап 4 переходит в ready).
        patched = await api.patch(f"{base}/sheets/1", json={"mask_status": "approved"})
        assert patched.status_code == 200
        after_approve = (await api.get(f"{base}/sheets")).json()
        ps = after_approve["pipeline_stages"]
        assert ps["reconciliation_unlocked"] is True
        assert ps["reconciliation_frozen"] is False
        assert ps["stages"][3]["status"] == "ready"
        if native_regions:
            for mode in ("multi_grid", "missing_line", "wrong_roi"):
                (monolith_tools / "mode").write_text(mode)
                response = await api.post(
                    f"{base}/jobs", json={"stage_mode": "axes_only", "force": True}
                )
                rerun = await _run_worker(
                    db_session, fake_storage, settings, response.json()["job_id"]
                )
                if mode == "wrong_roi":
                    assert rerun.status is JobStatus.FAILED
                elif mode == "multi_grid":
                    assert rerun.status is JobStatus.SUCCEEDED
                    assert cad_service.result_of(rerun)["region_multi_grid_pages"] == [1]
                    assert cad_service.result_of(rerun)["region_supported_pages"] == [1]
                else:
                    assert rerun.status is JobStatus.SUCCEEDED
                    assert cad_service.result_of(rerun)["region_supported_pages"] == []
                latest = (await api.get(f"{base}/sheets")).json()
                overlay = (await api.get(f"{base}/sheets/1/masks")).json()
                if mode == "multi_grid":
                    assert [g["building"] for g in overlay["region_grids"]] == ["1", "2"]
                    assert overlay["scale_confirmed"] is False
                    assert overlay["mm_per_pt"] is None
                    assert latest["pipeline_stages"]["scaled_pages"] == 0
                    assert latest["pipeline_stages"]["axes_pages"] == 1
                else:
                    assert overlay["region_grids"][0]["warnings"]
                assert latest["pipeline_stages"]["reconciliation_frozen"] is True


@pytest.mark.parametrize("mode", ["levels", "mixed", "broken", "wrong_pages", "wrong_masks"])
async def test_auto_masks_reads_levels_without_regions(
    mode: str,
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    monolith_tools: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Том одним PDF, без распознанных областей: маски прежние, отметки и высоты дописаны."""
    settings = monolith_settings(monolith_tools, tmp_path).model_copy(
        update={"cad_generators_root": str(monolith_tools.parent)}
    )
    confirmed = (
        STUB.replace('"confirmed" if 1 in scales_seen else "unconfirmed"', '"confirmed"')
        .replace('scales_seen[1]["mm_per_pdf_point_fitted"] if 1 in scales_seen else None', "100.0")
        .replace('scales_seen[1]["source"] if 1 in scales_seen else None', '"axis_grid"')
        .replace(
            'scales_seen[1]["status"] if 1 in scales_seen else None', '"dimension_checks_passed"'
        )
        # Пустая маска счёт вида останавливает, пометка на проверку — нет.
        .replace('"class": "column"', '"class": "review"')
        # Проход по областям масштаба листа не выдаёт.
        .replace('page["totals"] = [], {}', 'page["totals"], page["scale"] = [], {}, None')
    )
    (monolith_tools / "run_monolith.py").write_text(confirmed, encoding="utf-8")
    script = tmp_path / "views.py"
    script.write_text(
        f"mode = {mode!r}\n"
        + """
import hashlib, json, pathlib, sys
def path(flag):
    return pathlib.Path(sys.argv[sys.argv.index(flag)+1])
if mode == "broken":
    print("Traceback: MemoryError", file=sys.stderr)
    sys.exit(1)
# Без областей сценарий не вправе менять маски: край плиты принимает только прежний путь.
for flag in ("--axes", "--accept-supported-edges"):
    assert (flag in sys.argv) == (mode == "mixed"), flag
assert "--line-pages" not in sys.argv and "--neighbour-masks" not in sys.argv
assert json.loads(path("--exclusions").read_bytes()) == ({"1": []} if mode == "mixed" else {})
data = json.loads(path("--masks").read_bytes())
data["source"] = {"pdf_sha256": hashlib.sha256(path("--pdf").read_bytes()).hexdigest()}
params = json.loads(path("--params").read_bytes())
canonical = json.dumps(params, sort_keys=True, ensure_ascii=False, separators=(",",":"))
data["params"] = {"sha256": hashlib.sha256(canonical.encode()).hexdigest()}
if mode == "mixed":
    local, = json.loads(path("--axes").read_bytes())["pages"]
    assert local["page"] == 1
    data["pages"][0]["diagnostics"]["view_fallback"] = "scale_conflict"
for page in data["pages"]:
    walls = [e["id"] for e in page["elements"] if e["class"] == "wall" and e["polygons_pt"]]
    page["diagnostics"]["plan_views"] = {"views": [{
        "title": "Схема расположения стен", "floors": [1], "tops_mm": [3300], "source": "title",
        "uprights": {w: [{"height_mm": 3000, "above": "2"}] for w in walls},
    }]}
if mode == "wrong_pages":
    data["pages"].pop()
if mode == "wrong_masks":
    data["pages"][0]["elements"][0]["polygons_pt"][0][0][0][0] += 1
if pathlib.Path(__file__).with_name("step_down").exists():
    print("x" * 500 + "MemoryError", file=sys.stderr)
    sys.exit(1)
if pathlib.Path(__file__).with_name("nothing_read").exists():
    # Мягкий отказ движка: код выхода нулевой, лист с контурами не прочитан, второй пуст.
    for page in data["pages"]:
        failed = {"failed": "ValueError"} if page["page"] == 1 else {}
        page["diagnostics"]["plan_views"] = {"views": [], **failed}
path("--out").write_text(json.dumps(data),encoding="utf-8")
""",
        encoding="utf-8",
    )
    monkeypatch.setattr(monolith_handler, "_VIEW_MASKS_SCRIPT", script)
    _write_pins(
        tmp_path,
        monolith_tools / "params" / "v1.json",
        supports_axes_only=True,
        supports_plan_regions=True,
    )
    _set_mode(monolith_tools, "extended")
    async with build_api(make_context(), settings=settings) as api:
        project_id, revision_id = await _upload(api, BROKEN_PDF)
        base = _base_url(project_id, revision_id)
        if mode == "mixed":
            sheets = [Sheet(revision_id=uuid.UUID(revision_id), page_index=n) for n in (0, 1)]
            db_session.add_all(sheets)
            await db_session.flush()
            db_session.add(
                Region(
                    sheet_id=sheets[0].id,
                    external_block_id="plan",
                    ordinal=1,
                    block_type="image",
                    shape_type=RegionShape.RECTANGLE,
                    coords_norm=[0.0, 0.0, 0.8, 0.8],
                    raw_content_md="План стен",
                    legacy_metadata={"type": "план"},
                )
            )
            await db_session.commit()

        published: list[str] = []

        async def run(previous: str | None = None) -> Job:
            again = {"previous_job_id": previous} if previous else {}
            queued = await api.post(f"{base}/jobs", json={"stage_mode": "auto_masks", **again})
            assert queued.status_code == 202, queued.text
            return await _run_worker(db_session, fake_storage, settings, queued.json()["job_id"])

        async def build() -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
            job = await run()
            assert job.status is JobStatus.SUCCEEDED, job.error_message
            result = cad_service.result_of(job)
            key = next(a for a in result["artifacts"] if a["name"] == "monolith_pages.json")["key"]
            estimate = await api.get(f"{base}/slab-estimate", params={"job_id": str(job.id)})
            assert estimate.status_code == 200, estimate.text
            pages = json.loads(fake_storage.objects[key])["pages"]
            published.append(str(job.id))
            return result, {p["page"]: p for p in pages}, estimate.json()["sheet_volumes"]

        result, pages, volumes = await build()
        counted = mode in ("levels", "mixed")
        # Повторный разбор без отметок не заменяет публикацию с объёмом.
        for fault in ("step_down", "nothing_read") if counted else ():
            (tmp_path / fault).touch()
            failed = await run(published[0])
            (tmp_path / fault).unlink()
            assert failed.status is JobStatus.FAILED
            assert not failed.payload["cad_result"].get("artifacts")
            if fault == "nothing_read":
                assert "на листах, где раньше были: 1." in (failed.error_message or "")
            shown = await cad_monolith.published_masks(db_session, failed)
            assert shown and str(shown.id) == published[0]
            kept = await api.get(f"{base}/slab-estimate", params={"job_id": published[0]})
            assert kept.status_code == 200, kept.text
            assert kept.json()["sheet_volumes"] == volumes
        if not counted:
            # Объёма не было, терять нечего: контуры обновляются и при новом сбое.
            again = await run(published[0])
            assert again.status is JobStatus.SUCCEEDED, again.error_message
    assert sorted(pages) == result["processed_pages"] == [1, 2]
    assert [p["id"] for p in pages[1]["elements"]] == ["p1_w1", "p1_empty"]
    assert pages[1]["scale"]["mm_per_pt"] == 100
    assert set(pages[1]["axes"]["x_pt"]) == {"1", "2"}
    assert "view_masks" in result["timings_ms"]
    assert result.get("region_axis_pages") == ([1] if mode == "mixed" else None)
    views = {n: p["diagnostics"]["plan_views"] for n, p in pages.items()}
    if mode in ("levels", "mixed"):
        # Стена 9 x 2 м высотой 3 м.
        assert volumes["hold"] is None
        assert volumes["volumes_m3"] == {"upright": pytest.approx(54)}, volumes["not_counted"]
        assert all(v["views"][0]["tops_mm"] == [3300] for v in views.values())
        assert result["neighbour_masks"] == []
        assert "levels_failed" not in result
    else:
        # Маски опубликованы, причина отсутствия объёма видна у каждого листа.
        assert views == {n: {"views": [], "failed": "CAD_ENGINE_FAILED"} for n in (1, 2)}
        assert result["levels_failed"] == "CAD_ENGINE_FAILED"
        assert volumes["total_m3"] is None and "шаг разбора прервался" in volumes["hold"]
        assert {g["page"] for g in volumes["not_counted"]} == {1, 2}


async def test_auto_masks_keeps_protected_mask_when_scale_is_rejected(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    monolith_tools: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Отказ масштаба на защищённом листе: задание проходит, маска прежняя, причина видна."""
    settings = monolith_settings(monolith_tools, tmp_path).model_copy(
        update={"cad_generators_root": str(monolith_tools.parent)}
    )
    script = tmp_path / "views.py"
    script.write_text(
        """
import hashlib, json, pathlib, sys
def path(flag):
    return pathlib.Path(sys.argv[sys.argv.index(flag)+1])
data = json.loads(path("--masks").read_bytes())
data["source"] = {"pdf_sha256": hashlib.sha256(path("--pdf").read_bytes()).hexdigest()}
params = json.loads(path("--params").read_bytes())
canonical = json.dumps(params, sort_keys=True, ensure_ascii=False, separators=(",",":"))
data["params"] = {"sha256": hashlib.sha256(canonical.encode()).hexdigest()}
page, = data["pages"]
local, = json.loads(path("--axes").read_bytes())["pages"]
if "--protected-masks" in sys.argv:
    assert sys.argv[sys.argv.index("--legacy-pages")+1] == "1"
    page, = json.loads(path("--protected-masks").read_bytes())["pages"]
    page["diagnostics"].pop("protected_scale_rejection", None)
    if not pathlib.Path(__file__).with_name("scale_passed").exists():
        page["diagnostics"]["protected_scale_rejection"] = "printed_scale_veto"
    data["pages"] = [page]
else:
    page["diagnostics"] = local["diagnostics"]
    page["axes"] = local["diagnostics"]["region_candidates"][0]["axes"]
    page["scale"] = {"source":"axis_grid","status":"confirmed","mm_per_pt":35.28,
                     "engine_status":"dimension_checks_passed"}
    page["diagnostics"]["view_scales"] = {"1.1":dict(page["scale"], dimensions=[1,2])}
    page["elements"][0]["id"] = "local-wall"
    page["elements"][0]["details"]["roi"] = 1
    page["diagnostics"]["view_profiles"] = {"1": {"review_truncated": True}}
path("--out").write_text(json.dumps(data),encoding="utf-8")
""",
        encoding="utf-8",
    )
    monkeypatch.setattr(monolith_handler, "_VIEW_MASKS_SCRIPT", script)
    _write_pins(
        tmp_path,
        monolith_tools / "params" / "v1.json",
        supports_axes_only=True,
        supports_plan_regions=True,
    )
    monkeypatch.setattr(monolith_ai_calibrate, "run_monolith_ai_calibrate", None)
    async with build_api(make_context(), settings=settings) as api:
        project_id, revision_id = await _upload(api, BROKEN_PDF)
        base = _base_url(project_id, revision_id)
        sheet = Sheet(revision_id=uuid.UUID(revision_id), page_index=0)
        db_session.add(sheet)
        await db_session.flush()
        db_session.add(
            Region(
                sheet_id=sheet.id,
                external_block_id="plan",
                ordinal=1,
                block_type="image",
                shape_type=RegionShape.RECTANGLE,
                coords_norm=[0.0, 0.0, 0.8, 0.8],
                raw_content_md="План стен",
                legacy_metadata={"type": "план"},
            )
        )
        await db_session.commit()
        _set_mode(monolith_tools, "closed")
        queued = await api.post(f"{base}/jobs", json={"stage_mode": "auto_masks"})
        job = await _run_worker(db_session, fake_storage, settings, queued.json()["job_id"])
        assert job.status is JobStatus.SUCCEEDED, job.error_message
        first = cad_service.result_of(job)
        (before,) = (await api.get(f"{base}/sheets")).json()["sheets"]
        truncated = "Список спорных участков неполный: вид 1.1. Сверьте контур плиты с исходным PDF"
        assert truncated in before["qa_notes"]
        assert before["mask_status"] == "needs_review"
        masks = (await api.get(f"{base}/sheets/1/masks")).json()
        # Ранняя публикация: лист защищён и повторно не разбирается.
        job.payload = {**job.payload, "cad_result": {**first, "legacy_view_pages": [1]}}
        await db_session.commit()
        refresh = {"stage_mode": "auto_masks", "previous_job_id": str(job.id)}

        # Принятый человеком лист не даёт поставить повторный разбор: статус не снимается.
        approved = await api.patch(
            f"{base}/sheets/1",
            json={"mask_status": "approved", "expected_updated_at": before["updated_at"]},
        )
        assert approved.status_code == 200, approved.text
        refused = await api.post(f"{base}/jobs", json=refresh)
        assert refused.status_code == 409, refused.text
        (kept,) = (await api.get(f"{base}/sheets")).json()["sheets"]
        assert kept["mask_status"] == "approved"
        reopened = await api.patch(
            f"{base}/sheets/1",
            json={"mask_status": "ready", "expected_updated_at": kept["updated_at"]},
        )
        assert reopened.status_code == 200, reopened.text

        queued = await api.post(f"{base}/jobs", json=refresh)
        assert queued.status_code == 202, queued.text
        await _queued_before_replacement(db_session, queued.json()["job_id"], [1])
        updated = await _run_worker(db_session, fake_storage, settings, queued.json()["job_id"])
        assert updated.status is JobStatus.SUCCEEDED, updated.error_message
        result = cad_service.result_of(updated)
        assert result["polygons_sha256"] == first["polygons_sha256"]
        (after,) = (await api.get(f"{base}/sheets")).json()["sheets"]
        assert after["mask_status"] == "needs_review"
        assert (
            "Масштаб не подтверждён при повторной проверке: "
            "надпись масштаба противоречит размерным цепочкам. Оставлена прежняя маска"
        ) in after["qa_notes"]
        assert (await api.get(f"{base}/sheets/1/masks")).json()["elements"] == masks["elements"]

        # Повторная проверка прошла: машинные пометки прошлой попытки не остаются.
        stale = [
            next(note for note in after["qa_notes"] if "повторной проверке" in note),
            "Вне сетки корпуса: 3, в сборку не включены",
            "Список спорных участков неполный: вид 1.9. Сверьте контур плиты с исходным PDF",
        ]
        engineer = ["Масштаб сверен инженером по оси А", "Проверить узел"]
        edit = await api.patch(
            f"{base}/sheets/1",
            json={
                "mask_status": "needs_review",
                "qa_notes": [engineer[0], *after["qa_notes"], *stale[1:], engineer[1]],
                "expected_updated_at": after["updated_at"],
            },
        )
        assert edit.status_code == 200, edit.text
        (tmp_path / "scale_passed").touch()
        queued = await api.post(
            f"{base}/jobs", json={"stage_mode": "auto_masks", "previous_job_id": str(updated.id)}
        )
        assert queued.status_code == 202, queued.text
        await _queued_before_replacement(db_session, queued.json()["job_id"], [1])
        passed = await _run_worker(db_session, fake_storage, settings, queued.json()["job_id"])
        assert passed.status is JobStatus.SUCCEEDED, passed.error_message
        (final,) = (await api.get(f"{base}/sheets")).json()["sheets"]
        # Вычисленная заново пометка встаёт после сохранённых строк.
        kept = [note for note in edit.json()["qa_notes"] if note not in [*stale, truncated]]
        assert final["qa_notes"] == [*kept, truncated]
