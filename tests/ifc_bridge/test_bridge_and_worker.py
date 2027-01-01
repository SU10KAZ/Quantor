"""Связка ядра IFC с порталом, сверкой КР и воркером на синтетических данных."""

import importlib
import json
import os
import subprocess
import sys
import uuid
from dataclasses import asdict, replace
from datetime import UTC, datetime
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from typing import Any

import pytest

from tools.ifc_bridge import (
    ReviewArgs,
    SectionContext,
    WorkerReport,
    from_cad_engine_inventory,
    to_kr_acceptance_payload,
    to_model_building,
    verify_worker,
)
from tools.ifc_bridge.verify_worker import verify_worker_cli
from tools.ifc_core.contracts import (
    BuildResult,
    Polygon2D,
    ResolutionDecision,
    ResolvedElement,
    stable_global_id,
)
from tools.ifc_core.ifc_io import SlabSpec, ViewDefinition, write_slabs_ifc
from tools.ifc_core.moscow_profile import MAX_MOSCOW_IFC_BYTES, check_moscow_ifc

ROOT = Path(__file__).resolve().parents[2]
API = ROOT / "apps" / "api"
CAD_ENGINE = ROOT / "tools" / "cad_engine"

OUTER = ((0.0, 0.0), (5000.0, 0.0), (5000.0, 4000.0), (0.0, 4000.0))
HOLE = ((1000.0, 1000.0), (1000.0, 2000.0), (2000.0, 2000.0), (2000.0, 1000.0))
CTX = SectionContext(
    building_key="b1",
    building_label="Корпус 1",
    offset_x_mm=100.0,
    offset_y_mm=-50.0,
    offset_z_mm=1000.0,
)
SLAB = SlabSpec(
    element_key="slab-1",
    global_id=stable_global_id("slab-1"),
    mark="Пм-1",
    outer_mm=OUTER,
    holes_mm=(HOLE,),
    bottom_mm=3400.0,
    top_mm=3600.0,
    storey="Этаж 2",
)


@pytest.fixture(autouse=True)
def api_on_path(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.syspath_prepend(str(API))


def make_element(key: str = "slab-1", storey: str | None = None) -> ResolvedElement:
    return ResolvedElement(
        element_key=key,
        global_id=stable_global_id(key),
        kind="floor_slab",
        mark="Пм-1",
        storey=storey,
        plan_polygon_mm=Polygon2D(OUTER, (HOLE,), ("e1",)),
        bottom_mm=3400,
        top_mm=3600,
        evidence_ids=("e1", "e2"),
        resolution_source="confirmed",
        decision=ResolutionDecision(key, "resolved", "c1", ("e2",), "одна отметка"),
    )


def make_build(*elements: ResolvedElement) -> BuildResult:
    return BuildResult("build", None, None, elements, (), False)


def test_model_keeps_millimetres_offsets_holes_and_global_id() -> None:
    building = to_model_building(make_build(make_element()), ctx=CTX)

    assert (building.key, building.label) == ("b1", "Корпус 1")
    [storey] = building.storeys
    assert (storey.key, storey.label, storey.elevation_mm) == ("L1", "Этаж 1", 0.0)
    [solid] = storey.solids
    assert solid.key == "slab-1"
    assert solid.kind == "floor_slab"
    assert solid.global_id == stable_global_id("slab-1")
    assert (solid.z_bottom, solid.z_top) == (4400.0, 4600.0)
    assert solid.shell == tuple((x + 100, y - 50) for x, y in OUTER)
    assert solid.holes == (tuple((x + 100, y - 50) for x, y in HOLE),)
    assert solid.props == {"Марка": "Пм-1", "Источник": "e1, e2"}


def test_model_storeys_are_grouped_and_sorted() -> None:
    upper = replace(make_element("c", "Этаж 3"), bottom_mm=7000, top_mm=7200)
    lower = replace(make_element("d", "Этаж 2"), bottom_mm=3000)

    building = to_model_building(
        make_build(upper, make_element("a", "Этаж 2"), make_element("b"), lower),
        ctx=CTX,
    )

    assert [
        (storey.key, storey.elevation_mm, [solid.key for solid in storey.solids])
        for storey in building.storeys
    ] == [("L1", 0.0, ["b"]), ("Этаж 2", 4000.0, ["a", "d"]), ("Этаж 3", 8000.0, ["c"])]


def test_model_ifc_writes_core_global_id() -> None:
    building = to_model_building(make_build(make_element()), ctx=CTX)
    writer: Any = importlib.import_module("app.services.model_ifc")
    out = BytesIO()

    report = writer.model_ifc(
        [building],
        out,
        project_id=uuid.UUID(int=1),
        project_name="Synthetic",
        moment=datetime(2026, 1, 1, tzinfo=UTC),
    )

    assert report.written == {"floor_slab": 1}
    assert report.skipped == ()
    step = out.getvalue().decode("ascii")
    assert f"IFCSLAB('{stable_global_id('slab-1')}'" in step
    # Выдавливание на 200 мм: перевод в метры дал бы 0.2.
    assert ",200.0);" in step


def test_model_rejects_overflow_in_extra_hole() -> None:
    extra = Polygon2D(OUTER, (((1e308, 0), (1, 1), (0, 1)),), ("e1",))
    element = replace(make_element(), extra_polygons=(extra,))
    with pytest.raises(ValueError, match="non_finite_coordinates:slab-1"):
        to_model_building(make_build(element), ctx=replace(CTX, offset_x_mm=1e308))


def test_model_rejects_unknown_kind() -> None:
    element = replace(make_element(), kind="slab")

    with pytest.raises(ValueError, match="^unsupported_kind:slab$"):
        to_model_building(make_build(element), ctx=CTX)


def test_model_rejects_duplicates() -> None:
    first = make_element("a")
    same_id = replace(make_element("b"), global_id=first.global_id)
    same_key = replace(first, global_id=stable_global_id("b"))

    with pytest.raises(ValueError, match="duplicate_global_id"):
        to_model_building(make_build(first, same_id), ctx=CTX)
    with pytest.raises(ValueError, match="duplicate_element_key"):
        to_model_building(make_build(first, same_key), ctx=CTX)


@pytest.mark.parametrize(
    "global_id", ["", "0" * 21, "0" * 23, "0" * 21 + "-", "4" * 22]
)
def test_model_rejects_invalid_global_id(global_id: str) -> None:
    element = replace(make_element(), global_id=global_id)

    with pytest.raises(ValueError, match="invalid_global_id"):
        to_model_building(make_build(element), ctx=CTX)


def test_context_rejects_non_finite_offset() -> None:
    with pytest.raises(ValueError, match="конечным"):
        replace(CTX, offset_x_mm=float("nan"))


PDF_SHA = "a" * 64
IFC_SHA = "c" * 64


def make_inventory(**changes: object) -> dict[str, object]:
    return {
        "schema": "quantor.kr.review.v1",
        "source_sha256": PDF_SHA,
        "revision_id": "rev-1",
        "source_views": {"2": {"title": "План"}, "1": {}},
        "group": "g1",
        "elements": 1,
        "ledger_sha256": "b" * 64,
        "ifc_sha256": IFC_SHA,
        "clashes": [],
        "face_counts": {"clearance": 2},
        "faces": [{"code": "clearance"}, {"code": "clearance"}],
        **changes,
    }


REPORT = WorkerReport(
    schema_version=1,
    ifc_sha256=IFC_SHA,
    size_bytes=10,
    verification_ok=True,
    checked_elements=1,
    issues=(),
    measured_volumes_m3={},
    moscow_content_verified=True,
    moscow_reference_view_ok=True,
    moscow_entities_ok=True,
    moscow_disallowed_entities=(),
    moscow_schema_issues=(),
)


def make_payload(report: WorkerReport) -> ReviewArgs:
    return to_kr_acceptance_payload(
        baseline=from_cad_engine_inventory(
            make_inventory(group="old"), section_key="s1"
        ),
        rebuilt=from_cad_engine_inventory(make_inventory(), section_key="s1"),
        expected_pdf=frozenset({PDF_SHA}),
        parsed_pdf=frozenset({PDF_SHA}),
        verification=report,
    )


def run_review(monkeypatch: pytest.MonkeyPatch, payload: ReviewArgs) -> dict[str, Any]:
    monkeypatch.syspath_prepend(str(CAD_ENGINE))
    module: Any = importlib.import_module("kr_acceptance")
    result: dict[str, Any] = module.review(**payload)
    return result


def test_review_accepts_matching_payload(monkeypatch: pytest.MonkeyPatch) -> None:
    result = run_review(monkeypatch, make_payload(REPORT))

    assert result["reproduced"] is True
    assert result["issues"] == []
    assert result["totals"]["same_ledger"] == 1
    assert result["totals"]["gaps"] == 2
    assert result["totals"]["free_faces"] == 2
    assert result["accepted"] is False


@pytest.mark.parametrize(
    "report",
    [
        replace(REPORT, ifc_sha256="d" * 64),
        replace(REPORT, moscow_content_verified=False),
        replace(REPORT, verification_ok=False),
        replace(REPORT, issues=("дефект",)),
        replace(REPORT, verification_ok=None, checked_elements=0),
    ],
    ids=["other-file", "profile", "geometry", "issues", "geometry-not-checked"],
)
def test_review_rejects_unverified_file(
    monkeypatch: pytest.MonkeyPatch, report: WorkerReport
) -> None:
    result = run_review(monkeypatch, make_payload(report))

    assert result["reproduced"] is False
    assert result["issues"] == [{"code": "verification_failed", "group": "g1"}]


def test_payload_rejects_other_section() -> None:
    first = from_cad_engine_inventory(make_inventory(), section_key="s1")

    with pytest.raises(ValueError, match="section_mismatch"):
        to_kr_acceptance_payload(
            baseline=first,
            rebuilt=replace(first, section_key="s2"),
            expected_pdf=frozenset({PDF_SHA}),
            parsed_pdf=frozenset({PDF_SHA}),
            verification=REPORT,
        )


def test_inventory_is_read() -> None:
    raw = make_inventory()

    snapshot = from_cad_engine_inventory(raw, section_key="s1")

    assert snapshot.section_key == "s1"
    assert snapshot.source_views == ("1", "2")
    assert snapshot.face_counts == {"clearance": 2}
    assert snapshot.raw == raw


@pytest.mark.parametrize(
    "raw",
    [
        None,
        [],
        {},
        make_inventory(schema="quantor.kr.review.v2"),
        make_inventory(source_views={}),
        make_inventory(source_views=[]),
        make_inventory(source_views="1"),
        make_inventory(source_views=["1", "1"]),
        make_inventory(source_sha256="hash"),
        make_inventory(revision_id=" "),
        make_inventory(elements=True),
        make_inventory(elements=-1),
        make_inventory(clashes={}),
        make_inventory(face_counts={"clearance": "2"}),
        {key: value for key, value in make_inventory().items() if key != "ifc_sha256"},
    ],
)
def test_inventory_rejects_unknown_format(raw: object) -> None:
    with pytest.raises((ValueError, TypeError), match="^invalid_inventory:"):
        from_cad_engine_inventory(raw, section_key="s1")


def run_python(*args: str) -> subprocess.CompletedProcess[str]:
    paths = [str(ROOT), str(API), os.environ.get("PYTHONPATH", "")]
    return subprocess.run(
        [sys.executable, *args],
        cwd=ROOT,
        env={**os.environ, "PYTHONPATH": os.pathsep.join(filter(None, paths))},
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


def run_worker(
    path: Path, digest: str, *extra: str
) -> subprocess.CompletedProcess[str]:
    command = ["-m", "tools.ifc_bridge.verify_worker", "--ifc", str(path)]
    return run_python(*command, "--sha256", digest, *extra)


def write_ifc(
    tmp_path: Path,
    slab: SlabSpec = SLAB,
    view_definition: ViewDefinition = "ReferenceView_V1.2",
) -> tuple[Path, str]:
    path = tmp_path / "model.ifc"
    return path, write_slabs_ifc([slab], path, view_definition=view_definition)


def _legacy_expected(slab: SlabSpec) -> dict[str, object]:
    # Схема JSON воркера для плит с одним профилем.
    data = asdict(slab)
    assert not slab.extra_profiles_mm
    del data["extra_profiles_mm"]
    return data


def write_expected(tmp_path: Path, *slabs: SlabSpec) -> Path:
    path = tmp_path / "expected.json"
    path.write_text(json.dumps([_legacy_expected(s) for s in slabs]), encoding="utf-8")
    return path


def test_model_ifc_multi_solid_worker_with_in_memory_spec(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.services.model_ifc import model_ifc

    outer = tuple((x + 6000, y) for x, y in OUTER)
    hole = tuple((x + 6000, y) for x, y in HOLE)
    extra = Polygon2D(outer, (hole,), ("e1",))
    element = replace(make_element(), extra_polygons=(extra,))
    building = to_model_building(make_build(element), ctx=CTX)
    expected = replace(
        SLAB,
        outer_mm=tuple((x + 100, y - 50) for x, y in OUTER),
        holes_mm=(tuple((x + 100, y - 50) for x, y in HOLE),),
        bottom_mm=4400,
        top_mm=4600,
        extra_profiles_mm=(
            (
                tuple((x + 100, y - 50) for x, y in outer),
                (tuple((x + 100, y - 50) for x, y in hole),),
            ),
        ),
    )
    assert building.storeys[0].solids[0].extra_profiles == expected.extra_profiles_mm
    path = tmp_path / "multi.ifc"
    with path.open("wb") as stream:
        written = model_ifc(
            (building,),
            stream,
            project_id=uuid.UUID(int=1),
            project_name="Synthetic",
            moment=datetime(2026, 1, 1, tzinfo=UTC),
            view_definition="ReferenceView_V1.2",
        )
    assert written.written == {"floor_slab": 1} and not written.skipped
    step = path.read_bytes()
    assert step.count(b"IFCARBITRARYPROFILEDEFWITHVOIDS(") == 2
    assert step.count(b"IFCINDEXEDPOLYCURVE(") == 4
    assert b"IFCOPENINGELEMENT(" not in step
    digest = sha256(step).hexdigest()
    result = run_worker(path, digest)
    assert result.returncode == 0, result.stdout + result.stderr
    assert json.loads(result.stdout)["moscow_content_verified"] is True

    # JSON воркера пока описывает один профиль. Для проверки геометрии передаём
    # готовый эталон, сам IFC и его объём воркер читает с диска через IfcOpenShell.
    monkeypatch.setattr(verify_worker, "_read_expected", lambda path: (expected,))
    report = verify_worker._verify(path, digest, tmp_path / "expected.json")
    assert report.verification_ok and report.checked_elements == 1, report.issues
    assert report.measured_volumes_m3 == {element.global_id: pytest.approx(7.6)}
    assert report.moscow_content_verified


def test_worker_accepts_reference_view(tmp_path: Path) -> None:
    path, digest = write_ifc(tmp_path)

    result = run_worker(path, digest)

    assert result.returncode == 0, result.stdout + result.stderr
    report = json.loads(result.stdout)
    assert report["schema_version"] == 1
    assert report["ifc_sha256"] == digest
    assert report["size_bytes"] == path.stat().st_size
    assert "ifc_size_bytes" not in report
    assert report["model_inventory"] == [
        ["IfcBuildingStorey", 1],
        ["IfcSlab", 1],
        ["IfcOpeningElement", 1],
    ]
    assert report["moscow_content_verified"] is True
    assert report["verification_ok"] is None
    assert report["checked_elements"] == 0
    assert report["issues"] == []
    assert report["submission_ready"] is False


def test_worker_inventory_merges_standard_case(tmp_path: Path) -> None:
    path = tmp_path / "model.ifc"
    other = replace(
        SLAB,
        element_key="slab-2",
        global_id=stable_global_id("slab-2"),
        storey="Этаж 3",
        bottom_mm=6400.0,
        top_mm=6600.0,
    )
    write_slabs_ifc([SLAB, other], path)
    step = path.read_bytes()
    assert step.count(b"IFCSLAB(") == 2
    step = step.replace(b"IFCSLAB(", b"IFCSLABSTANDARDCASE(", 1)
    path.write_bytes(step)

    report = verify_worker._verify(path, sha256(step).hexdigest(), None)

    assert report.model_inventory == (
        ("IfcBuildingStorey", 2),
        ("IfcSlab", 2),
        ("IfcOpeningElement", 2),
    )
    assert report.size_bytes == len(step)
    # Подсчёт не делает тип допустимым для ReferenceView.
    assert report.moscow_disallowed_entities == ("IFCSLABSTANDARDCASE",)
    assert report.submission_ready is False


def test_worker_inventory_covers_all_classes(tmp_path: Path) -> None:
    path, _ = write_ifc(tmp_path)
    profile = check_moscow_ifc(path, run_ifcopenshell_validate=False)
    step_types = (
        "IFCBEAM",
        "IFCBEAMSTANDARDCASE",
        "IFCBEAMTYPE",
        "IFCBUILDINGSTOREY",
        "IFCCOLUMN",
        "IFCCOLUMNSTANDARDCASE",
        "IFCGRID",
        "IFCGRIDAXIS",
        "IFCOPENINGELEMENT",
        "IFCSLAB",
        "IFCSLABELEMENTEDCASE",
        "IFCSLABSTANDARDCASE",
        "IFCWALL",
        "IFCWALLELEMENTEDCASE",
        "IFCWALLSTANDARDCASE",
    )
    profile = replace(profile, entity_counts=tuple((name, 1) for name in step_types))

    assert verify_worker._model_inventory(profile) == (
        ("IfcBuildingStorey", 1),
        ("IfcSlab", 3),
        ("IfcWall", 3),
        ("IfcColumn", 2),
        ("IfcBeam", 2),
        ("IfcOpeningElement", 1),
        ("IfcGrid", 1),
    )
    assert verify_worker._model_inventory(replace(profile, entity_counts=())) == ()


def test_worker_has_no_inventory_for_damaged_file(tmp_path: Path) -> None:
    path, _ = write_ifc(tmp_path)
    step = path.read_bytes().replace(b"END-ISO-10303-21;", b"")
    path.write_bytes(step)

    report = verify_worker._verify(path, sha256(step).hexdigest(), None)

    assert "moscow:spf" in report.issues
    assert report.model_inventory == ()


def test_worker_checks_expected_slabs(tmp_path: Path) -> None:
    path, digest = write_ifc(tmp_path)
    expected = write_expected(tmp_path, SLAB)
    out = tmp_path / "report.json"

    result = run_worker(
        path, digest, "--expected-json", str(expected), "--out-json", str(out)
    )

    assert result.returncode == 0, result.stdout + result.stderr
    report = json.loads(result.stdout)
    assert report["verification_ok"] is True
    assert report["checked_elements"] == 1
    assert report["measured_volumes_m3"] == {SLAB.global_id: pytest.approx(3.8)}
    assert json.loads(out.read_text(encoding="utf-8")) == report


def test_worker_detects_solid_slab(tmp_path: Path) -> None:
    path, digest = write_ifc(tmp_path, replace(SLAB, holes_mm=()))
    expected = write_expected(tmp_path, SLAB)

    result = run_worker(path, digest, "--expected-json", str(expected))

    assert result.returncode == 1, result.stdout + result.stderr
    report = json.loads(result.stdout)
    assert report["moscow_content_verified"] is True
    assert report["verification_ok"] is False
    assert report["issues"]
    assert report["submission_ready"] is False


def test_worker_rejects_coordination_view(tmp_path: Path) -> None:
    path, digest = write_ifc(tmp_path, view_definition="CoordinationView")

    result = run_worker(path, digest)

    assert result.returncode == 1, result.stdout + result.stderr
    report = json.loads(result.stdout)
    assert report["moscow_content_verified"] is False
    assert report["moscow_reference_view_ok"] is False
    assert "IFCPOLYLINE" in report["moscow_disallowed_entities"]


def test_worker_rejects_other_sha256(tmp_path: Path) -> None:
    path, _ = write_ifc(tmp_path)

    result = run_worker(path, "0" * 64)

    assert result.returncode == 2
    assert result.stdout == ""
    assert "ifc_sha256_mismatch" in result.stderr


@pytest.mark.parametrize(
    "expected",
    [
        "{",
        "{}",
        "[]",
        "[{}]",
        json.dumps([_legacy_expected(SLAB) | {"extra": 1}]),
        json.dumps([_legacy_expected(SLAB), _legacy_expected(SLAB)]),
        json.dumps([_legacy_expected(SLAB) | {"top_mm": float("nan")}]),
        json.dumps([_legacy_expected(SLAB) | {"top_mm": SLAB.bottom_mm}]),
        json.dumps([_legacy_expected(SLAB) | {"outer_mm": [[0, 0], [1, 1]]}]),
    ],
)
def test_worker_rejects_bad_expected_json(
    tmp_path: Path, capsys: pytest.CaptureFixture[str], expected: str
) -> None:
    path, digest = write_ifc(tmp_path)
    expected_path = tmp_path / "expected.json"
    expected_path.write_text(expected, encoding="utf-8")
    args = ["--ifc", str(path), "--sha256", digest]

    code = verify_worker_cli([*args, "--expected-json", str(expected_path)])

    assert code == 2
    assert capsys.readouterr().out == ""


def test_worker_rejects_missing_and_oversized_file(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "big.ifc"
    args = ["--ifc", str(path), "--sha256", "0" * 64]

    assert verify_worker_cli(args) == 2
    # Разреженный файл: место на диске не занимает.
    with path.open("wb") as stream:
        stream.truncate(MAX_MOSCOW_IFC_BYTES + 1)
    assert verify_worker_cli(args) == 2

    captured = capsys.readouterr()
    assert captured.out == ""
    assert "файл не найден" in captured.err
    assert "файл больше" in captured.err


def test_worker_never_overwrites_input(tmp_path: Path) -> None:
    path, digest = write_ifc(tmp_path)

    args = ["--ifc", str(path), "--sha256", digest, "--out-json", str(path)]

    assert verify_worker_cli(args) == 2
    assert sha256(path.read_bytes()).hexdigest() == digest


@pytest.mark.parametrize(
    "module",
    [
        "tools.ifc_bridge",
        "tools.ifc_bridge.contracts",
        "tools.ifc_bridge.model",
        "tools.ifc_bridge.acceptance",
        # `model.py` загружает его при вызове, а не при импорте.
        "app.services.model_ifc",
    ],
)
def test_import_does_not_load_ifcopenshell(module: str) -> None:
    code = (
        "import importlib, sys; importlib.import_module(sys.argv[1]); "
        "loaded = [m for m in sys.modules if m.startswith('ifcopenshell')]; "
        "sys.exit(' '.join(loaded) or 0)"
    )

    result = run_python("-c", code, module)

    assert result.returncode == 0, result.stderr
    assert result.stderr.strip() == ""
