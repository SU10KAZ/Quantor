"""Эталон из нескольких профилей и отчёт HTML воркера на синтетических данных."""

import json
from dataclasses import asdict, replace
from pathlib import Path

import pytest

from tools.ifc_bridge import WorkerReport, render_verification_report
from tools.ifc_bridge.verify_worker import _read_expected, verify_worker_cli
from tools.ifc_core.contracts import stable_global_id
from tools.ifc_core.ifc_io import SlabSpec, write_slabs_ifc
from tools.ifc_core.moscow_profile import UNCHECKED_SUBMISSION_ITEMS

OUTER = ((0.0, 0.0), (5000.0, 0.0), (5000.0, 4000.0), (0.0, 4000.0))
HOLE = ((1000.0, 1000.0), (1000.0, 2000.0), (2000.0, 2000.0), (2000.0, 1000.0))
EXTRA_OUTER = tuple((x + 6000, y) for x, y in OUTER)
EXTRA_HOLE = tuple((x + 6000, y) for x, y in HOLE)
SLAB = SlabSpec(
    element_key="slab-1",
    global_id=stable_global_id("slab-1"),
    mark="Пм-1",
    outer_mm=OUTER,
    holes_mm=(HOLE,),
    bottom_mm=3400.0,
    top_mm=3600.0,
)
MULTI_SLAB = replace(SLAB, extra_profiles_mm=((EXTRA_OUTER, (EXTRA_HOLE,)),))
EXTRA_JSON: dict[str, object] = {"outer_mm": EXTRA_OUTER, "holes_mm": [EXTRA_HOLE]}

REPORT = WorkerReport(
    schema_version=1,
    ifc_sha256="a" * 64,
    size_bytes=10,
    verification_ok=True,
    checked_elements=2,
    issues=(),
    measured_volumes_m3={"gid-b": 1.25, "gid-a": 2.5},
    moscow_content_verified=True,
    moscow_reference_view_ok=True,
    moscow_entities_ok=True,
    moscow_disallowed_entities=(),
    moscow_schema_issues=(),
)
LEGACY_REPORT = replace(
    REPORT,
    moscow_content_verified=False,
    moscow_reference_view_ok=False,
    moscow_entities_ok=False,
    moscow_disallowed_entities=("IFCPOLYLINE",),
)
SCRIPT = "<script>alert(1)</script>"


def write_expected(tmp_path: Path, **extra: object) -> Path:
    slab: dict[str, object] = {
        "element_key": SLAB.element_key,
        "global_id": SLAB.global_id,
        "mark": SLAB.mark,
        "outer_mm": OUTER,
        "holes_mm": [HOLE],
        "bottom_mm": SLAB.bottom_mm,
        "top_mm": SLAB.top_mm,
    }
    path = tmp_path / "expected.json"
    path.write_text(json.dumps([slab | extra]), encoding="utf-8")
    return path


def test_expected_reads_all_profiles(tmp_path: Path) -> None:
    path = write_expected(tmp_path, extra_profiles_mm=[EXTRA_JSON])

    assert _read_expected(path) == (MULTI_SLAB,)


def test_expected_profile_defaults(tmp_path: Path) -> None:
    assert _read_expected(write_expected(tmp_path)) == (SLAB,)

    path = write_expected(tmp_path, extra_profiles_mm=[{"outer_mm": EXTRA_OUTER}])
    (slab,) = _read_expected(path)
    assert slab.extra_profiles_mm == ((EXTRA_OUTER, ()),)


def test_cli_checks_all_profiles(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    ifc_path = tmp_path / "model.ifc"
    digest = write_slabs_ifc([MULTI_SLAB], ifc_path)
    args = ["--ifc", str(ifc_path), "--sha256", digest, "--expected-json"]

    expected = write_expected(tmp_path, extra_profiles_mm=[EXTRA_JSON])
    code = verify_worker_cli([*args, str(expected)])

    captured = capsys.readouterr()
    assert code == 0, captured.out + captured.err
    report = json.loads(captured.out)
    assert report["verification_ok"] is True
    assert report["measured_volumes_m3"] == {SLAB.global_id: pytest.approx(7.6)}

    # Эталон без второго профиля не должен подтвердить тот же файл.
    assert verify_worker_cli([*args, str(write_expected(tmp_path))]) == 1


@pytest.mark.parametrize(
    ("extra", "error", "match"),
    [
        (EXTRA_JSON, TypeError, "список профилей"),
        (None, TypeError, "список профилей"),
        ([[EXTRA_OUTER, []]], TypeError, "профиль в extra_profiles_mm"),
        ([{"holes_mm": []}], ValueError, "набор полей extra_profiles_mm"),
        ([EXTRA_JSON | {"note": 1}], ValueError, "набор полей extra_profiles_mm"),
        ([EXTRA_JSON | {"holes_mm": {}}], TypeError, "holes_mm"),
        (
            [{"outer_mm": [[0, 0], [float("nan"), 0], [1, 1]]}],
            ValueError,
            "конечным",
        ),
        (
            [EXTRA_JSON | {"holes_mm": [[[0, 0], [float("inf"), 0], [1, 1]]]}],
            ValueError,
            "конечным",
        ),
    ],
    ids=[
        "not-list",
        "null",
        "entry-not-dict",
        "no-outer",
        "unknown-key",
        "holes-not-list",
        "nan-outer",
        "inf-hole",
    ],
)
def test_malformed_extra_profiles_are_rejected(
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    extra: object,
    error: type[Exception],
    match: str,
) -> None:
    expected = write_expected(tmp_path, extra_profiles_mm=extra)
    with pytest.raises(error, match=match):
        _read_expected(expected)

    ifc_path = tmp_path / "model.ifc"
    digest = write_slabs_ifc([SLAB], ifc_path)
    args = ["--ifc", str(ifc_path), "--sha256", digest]
    assert verify_worker_cli([*args, "--expected-json", str(expected)]) == 2
    assert capsys.readouterr().out == ""


def test_report_passes_clean_reference_view() -> None:
    html = render_verification_report(REPORT)

    assert html.startswith('<!DOCTYPE html>\n<html lang="ru">')
    assert "ПРОЙДЕНО" in html
    assert "ЕСТЬ ЗАМЕЧАНИЯ" not in html
    assert REPORT.ifc_sha256 in html
    assert "<code>ReferenceView_V1.2</code>" in html
    assert "CoordinationView" not in html
    assert html.index("gid-a") < html.index("gid-b")
    assert "2.5000 м³" in html
    assert "1.2500 м³" in html
    assert "<strong>3.7500 м³</strong>" in html


@pytest.mark.parametrize("report", [REPORT, LEGACY_REPORT], ids=["clean", "legacy"])
def test_report_never_confirms_submission(report: WorkerReport) -> None:
    html = render_verification_report(report)

    assert "submission_ready = False" in html
    assert "Не готово к сдаче" in html
    for item in UNCHECKED_SUBMISSION_ITEMS:
        assert item in html


def test_report_shows_all_defects() -> None:
    html = render_verification_report(
        replace(
            REPORT,
            verification_ok=False,
            issues=("смещён профиль",),
            moscow_content_verified=False,
            moscow_entities_ok=False,
            moscow_disallowed_entities=("IFCPOLYLINE",),
            moscow_schema_issues=("нет атрибута",),
        )
    )

    assert "ЕСТЬ ЗАМЕЧАНИЯ" in html
    assert "ПРОЙДЕНО" not in html
    for text in ("смещён профиль", "IFCPOLYLINE", "нет атрибута"):
        assert text in html


@pytest.mark.parametrize(
    "report",
    [
        replace(REPORT, moscow_content_verified=False),
        replace(REPORT, verification_ok=False),
        replace(REPORT, issues=("дефект",)),
        replace(REPORT, moscow_disallowed_entities=("IFCPOLYLINE",)),
        replace(REPORT, moscow_schema_issues=("дефект",)),
    ],
    ids=["content", "geometry", "issues", "entities", "schema"],
)
def test_any_single_defect_blocks_pass(report: WorkerReport) -> None:
    html = render_verification_report(report)

    assert "ЕСТЬ ЗАМЕЧАНИЯ" in html
    assert "ПРОЙДЕНО" not in html


def test_report_without_expected_geometry() -> None:
    report = replace(
        REPORT, verification_ok=None, checked_elements=0, measured_volumes_m3={}
    )

    html = render_verification_report(report)

    assert "ПРОЙДЕНО" in html
    assert "Не сверялась" in html
    assert "Объёмы не измерялись" in html


def test_report_explains_legacy_view() -> None:
    html = render_verification_report(LEGACY_REPORT)

    assert "ЕСТЬ ЗАМЕЧАНИЯ" in html
    assert "О профиле CoordinationView" in html
    assert "не дефект файла" in html
    assert "<code>ReferenceView_V1.2</code>" not in html


def test_report_escapes_dynamic_text() -> None:
    report = replace(
        REPORT,
        ifc_sha256=SCRIPT,
        issues=(SCRIPT,),
        moscow_schema_issues=(SCRIPT,),
        moscow_disallowed_entities=(SCRIPT,),
        measured_volumes_m3={SCRIPT: 1.0},
    )

    html = render_verification_report(report, title=f"\"'{SCRIPT}")

    assert "<script" not in html
    # Заголовок выводится дважды, остальные пять строк - по одному разу.
    assert html.count("&lt;script&gt;alert(1)&lt;/script&gt;") == 7
    assert html.count("&quot;&#x27;&lt;script&gt;") == 2


@pytest.mark.parametrize(
    ("size_bytes", "text"),
    [
        (0, "0 Б"),
        (1023, "1023 Б"),
        (1024, "1.0 КБ"),
        (1536, "1.5 КБ"),
        (1024**2, "1.0 МБ"),
        (5 * 1024**2 // 2, "2.5 МБ"),
    ],
)
def test_report_formats_file_size(size_bytes: int, text: str) -> None:
    html = render_verification_report(replace(REPORT, size_bytes=size_bytes))

    assert "<h2>Состав модели IFC</h2>" in html
    assert f"<dt>Размер файла</dt><dd>{text}</dd>" in html
    assert "Данных о составе по классам нет" in html
    assert "submission_ready = False" in html


def test_report_shows_model_inventory() -> None:
    inventory = (
        ("IfcBuildingStorey", 2),
        ("IfcSlab", 12),
        ("IfcWall", 34),
        ("IfcColumn", 5),
        ("IfcBeam", 6),
        ("IfcOpeningElement", 7),
        ("IfcGrid", 1),
    )
    html = render_verification_report(
        replace(REPORT, size_bytes=2048, model_inventory=inventory)
    )

    assert html.count("<h2>Состав модели IFC</h2>") == 1
    assert "<dt>Размер файла</dt><dd>2.0 КБ</dd>" in html
    assert "Данных о составе по классам нет" not in html
    assert "submission_ready = False" in html
    for name, count in (
        ("Этажи", 2),
        ("Плиты", 12),
        ("Стены", 34),
        ("Колонны", 5),
        ("Балки", 6),
        ("Проёмы и отверстия", 7),
        ("Сетки осей", 1),
    ):
        assert (
            f'<td data-label="Класс элементов">{name}</td>'
            f'<td data-label="Количество">{count}</td>'
        ) in html


def test_report_escapes_unknown_class() -> None:
    inventory = ((SCRIPT, 1), ("IfcRoof", 2))
    html = render_verification_report(replace(REPORT, model_inventory=inventory))

    assert "<script" not in html
    assert html.count("&lt;script&gt;alert(1)&lt;/script&gt;") == 1
    assert '<td data-label="Класс элементов">IfcRoof</td>' in html


def test_report_accepts_data_without_inventory() -> None:
    data = asdict(REPORT)
    del data["model_inventory"]

    report = WorkerReport(**data)

    assert report == REPORT
    assert report.model_inventory == ()
    html = render_verification_report(report)
    assert "<dt>Размер файла</dt><dd>10 Б</dd>" in html
    assert "Данных о составе по классам нет" in html


@pytest.mark.parametrize("report", [REPORT, LEGACY_REPORT], ids=["clean", "legacy"])
def test_report_has_no_external_resources(report: WorkerReport) -> None:
    html = render_verification_report(report)

    for token in ("<script", "<link", "http://", "https://", "@import", "url("):
        assert token not in html


@pytest.mark.parametrize("volume", [float("nan"), float("inf"), float("-inf")])
def test_report_rejects_non_finite_volume(volume: float) -> None:
    with pytest.raises(ValueError, match="конечным"):
        render_verification_report(replace(REPORT, measured_volumes_m3={"g": volume}))
