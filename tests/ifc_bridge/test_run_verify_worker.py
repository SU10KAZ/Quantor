"""Запуск проверки IFC с ключом -I и пустым окружением на синтетических файлах."""

import json
import subprocess
import sys
from dataclasses import asdict, replace
from hashlib import sha256
from pathlib import Path

import pytest

from tools.ifc_core.contracts import stable_global_id
from tools.ifc_core.ifc_io import SlabSpec, ViewDefinition, write_slabs_ifc

ROOT = Path(__file__).resolve().parents[2]
RUNNER = ROOT / "tools" / "ifc_bridge" / "run_verify_worker.py"
SLAB = SlabSpec(
    element_key="slab-1",
    global_id=stable_global_id("slab-1"),
    mark="Пм-1",
    outer_mm=((0.0, 0.0), (5000.0, 0.0), (5000.0, 4000.0), (0.0, 4000.0)),
    holes_mm=(
        ((1000.0, 1000.0), (1000.0, 2000.0), (2000.0, 2000.0), (2000.0, 1000.0)),
    ),
    bottom_mm=3400.0,
    top_mm=3600.0,
    storey="Этаж 2",
)


def run_isolated(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-I", *args],
        cwd=cwd,
        env={},
        capture_output=True,
        encoding="utf-8",
        timeout=120,
        check=False,
    )


def run_runner(cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return run_isolated(cwd, str(RUNNER), *args)


@pytest.fixture(scope="module")
def isolated_ifcopenshell(tmp_path_factory: pytest.TempPathFactory) -> None:
    # Пакет мог прийти в pytest через PYTHONPATH, которого запуск с -I не видит.
    code = (
        "import sys; from importlib.util import find_spec; "
        "sys.exit(3 if find_spec('ifcopenshell') is None else 0)"
    )
    result = run_isolated(tmp_path_factory.mktemp("probe"), "-c", code)
    if result.returncode == 3:
        pytest.skip("в интерпретаторе нет ifcopenshell")
    assert result.returncode == 0, result.stderr


def write_ifc(
    tmp_path: Path,
    slab: SlabSpec = SLAB,
    view_definition: ViewDefinition = "ReferenceView_V1.2",
) -> tuple[Path, str]:
    path = tmp_path / "model.ifc"
    return path, write_slabs_ifc([slab], path, view_definition=view_definition)


def assert_not_run(result: subprocess.CompletedProcess[str], html: Path) -> None:
    assert result.returncode == 2, result.stdout + result.stderr
    assert result.stdout == ""
    assert result.stderr.strip()
    assert not html.exists()


@pytest.mark.usefixtures("isolated_ifcopenshell")
def test_self_check(tmp_path: Path) -> None:
    result = run_runner(tmp_path, "--self-check")

    assert result.returncode == 0, result.stderr
    assert result.stdout == ""


@pytest.mark.usefixtures("isolated_ifcopenshell")
def test_reference_view_passes(tmp_path: Path) -> None:
    path, digest = write_ifc(tmp_path)
    html = tmp_path / "reports" / "ifc" / "report.html"
    args = ["--ifc", str(path), "--sha256", digest.upper(), "--html-out", str(html)]

    result = run_runner(tmp_path, *args)

    assert result.returncode == 0, result.stdout + result.stderr
    report = json.loads(result.stdout)
    assert report["ifc_sha256"] == digest
    assert report["moscow_content_verified"] is True
    assert report["verification_ok"] is None
    assert report["submission_ready"] is False
    text = html.read_text(encoding="utf-8")
    assert "ПРОЙДЕНО" in text
    assert "<title>Отчёт проверки IFC Quantor</title>" in text
    # Временный файл рядом с отчётом не остаётся.
    assert list(html.parent.iterdir()) == [html]


@pytest.mark.usefixtures("isolated_ifcopenshell")
def test_coordination_view_still_gets_html(tmp_path: Path) -> None:
    path, digest = write_ifc(tmp_path, view_definition="CoordinationView")
    html = tmp_path / "report.html"
    html.write_text("прежний отчёт", encoding="utf-8")
    args = ["--ifc", str(path), "--sha256", digest, "--html-out", str(html)]

    result = run_runner(tmp_path, *args, "--title", "Model <A>")

    assert result.returncode == 1, result.stdout + result.stderr
    report = json.loads(result.stdout)
    assert report["moscow_reference_view_ok"] is False
    assert report["moscow_content_verified"] is False
    text = html.read_text(encoding="utf-8")
    assert "О профиле CoordinationView" in text
    assert "ReferenceView_V1.2 не объявлен" in text
    assert "ПРОЙДЕНО" not in text
    assert "<title>Model &lt;A&gt;</title>" in text


@pytest.mark.usefixtures("isolated_ifcopenshell")
@pytest.mark.parametrize("same_geometry", [True, False])
def test_expected_slabs_decide_exit_code(tmp_path: Path, same_geometry: bool) -> None:
    slab = SLAB if same_geometry else replace(SLAB, holes_mm=())
    path, digest = write_ifc(tmp_path, slab)
    expected = tmp_path / "expected.json"
    expected.write_text(json.dumps([asdict(SLAB)]), encoding="utf-8")
    html = tmp_path / "report.html"
    args = ["--ifc", str(path), "--sha256", digest, "--html-out", str(html)]

    result = run_runner(tmp_path, *args, "--expected-json", str(expected))

    assert result.returncode == (0 if same_geometry else 1), result.stderr
    report = json.loads(result.stdout)
    assert report["moscow_content_verified"] is True
    assert report["verification_ok"] is same_geometry
    assert report["checked_elements"] == 1
    assert bool(report["issues"]) is not same_geometry
    assert ("ПРОЙДЕНО" in html.read_text(encoding="utf-8")) is same_geometry


def test_missing_file_is_not_a_defect(tmp_path: Path) -> None:
    html = tmp_path / "report.html"
    args = ["--ifc", str(tmp_path / "none.ifc"), "--sha256", "0" * 64]

    result = run_runner(tmp_path, *args, "--html-out", str(html))

    assert_not_run(result, html)


@pytest.mark.parametrize("digest", ["0" * 64, "abc"])
def test_wrong_sha256_is_not_a_defect(tmp_path: Path, digest: str) -> None:
    path, _ = write_ifc(tmp_path)
    html = tmp_path / "report.html"
    args = ["--ifc", str(path), "--sha256", digest, "--html-out", str(html)]

    result = run_runner(tmp_path, *args)

    assert_not_run(result, html)


@pytest.mark.parametrize("given", ["--ifc", "--sha256"])
def test_both_arguments_are_required(tmp_path: Path, given: str) -> None:
    path, digest = write_ifc(tmp_path)
    html = tmp_path / "report.html"
    value = str(path) if given == "--ifc" else digest

    result = run_runner(tmp_path, given, value, "--html-out", str(html))

    assert_not_run(result, html)
    assert "--self-check" in result.stderr


def test_html_never_overwrites_input(tmp_path: Path) -> None:
    path, digest = write_ifc(tmp_path)
    args = ["--ifc", str(path), "--sha256", digest, "--html-out", str(path)]

    result = run_runner(tmp_path, *args)

    assert result.returncode == 2
    assert result.stdout == ""
    assert sha256(path.read_bytes()).hexdigest() == digest
