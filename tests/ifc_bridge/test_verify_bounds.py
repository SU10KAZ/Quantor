"""Границы диагностики и публикация отчётов на синтетических данных."""

import json
import logging
import os
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, replace
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import BinaryIO

import pytest
from ifc_core.test_moscow_profile import (
    RECORDS,
    accept_all,
    fake_ifcopenshell,
    make_ifc,
    save,
)
from pydantic import ValidationError

from tools.ifc_bridge import WorkerReport, run_verify_worker, verify_worker
from tools.ifc_core.contracts import VerificationReport
from tools.ifc_core.moscow_profile import check_moscow_ifc

from .test_worker_report import REPORT

TRUNCATED = "diagnostics_truncated"
LONG_MESSAGE = 'Ошибка "схемы"\n🚧' * 500


def test_unknown_types_and_schema_share_worker_budget(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def validate(path: str, logger: logging.Logger) -> None:
        for _ in range(200):
            logger.error("%s", LONG_MESSAGE)

    fake_ifcopenshell(monkeypatch, validate)
    # Различия только за пределами сохраняемого префикса.
    types = [f"IFC{'X' * 512}{i}()" for i in range(2048)]
    extra = [*types, "IFCWALL()", "IFCSLABSTANDARDCASE()", "IFCSLABSTANDARDCASE()"]
    path = save(tmp_path, make_ifc(*extra))
    profile = check_moscow_ifc(path)
    assert profile.spf_ok and not profile.entities_ok
    assert not profile.schema_validated and not profile.content_verified
    assert profile.entity_count == len(RECORDS) + len(extra)
    assert profile.entity_counts_truncated
    assert len(profile.entity_counts) <= 1024
    assert all(len(name) <= 128 for name, _ in profile.entity_counts)
    assert dict(profile.entity_counts)["IFCWALL"] == 1
    assert dict(profile.entity_counts)["IFCSLABSTANDARDCASE"] == 2
    assert 2 < len(profile.disallowed_entities) <= 256
    assert profile.disallowed_entities[-1] == TRUNCATED
    assert profile.schema_issues[-1] == TRUNCATED
    assert max(map(len, profile.schema_issues)) <= 512
    assert len(json.dumps(profile.schema_issues).encode()) <= 32 * 1024

    report = verify_worker._verify(path, profile.ifc_sha256, None)
    assert not report.moscow_content_verified and not report.submission_ready
    assert not report.moscow_entities_ok
    assert dict(report.model_inventory)["IfcSlab"] == 3
    assert report.moscow_disallowed_entities[-1] == TRUNCATED
    assert report.moscow_schema_issues[-1] == TRUNCATED
    assert len(json.dumps(asdict(report)).encode()) <= 64 * 1024


@pytest.mark.parametrize("count", [256, 257, 2048])
def test_type_limits_without_name_clipping(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, count: int
) -> None:
    fake_ifcopenshell(monkeypatch, accept_all)
    path = save(tmp_path, make_ifc(*(f"IFCUNKNOWN{i}()" for i in range(count))))
    profile = check_moscow_ifc(path)
    assert profile.spf_ok and profile.schema_validated
    assert not profile.entities_ok and not profile.content_verified
    assert len(profile.disallowed_entities) == 256
    assert (profile.disallowed_entities[-1] == TRUNCATED) is (count > 256)
    assert profile.entity_counts_truncated is (count > 1024)
    assert profile.entity_count == len(RECORDS) + count


def test_single_long_validator_exception_is_marked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def validate(path: str, logger: logging.Logger) -> None:
        raise RuntimeError(LONG_MESSAGE)

    fake_ifcopenshell(monkeypatch, validate)
    profile = check_moscow_ifc(save(tmp_path, make_ifc()))
    assert not profile.schema_validated and not profile.content_verified
    message, marker = profile.schema_issues
    assert "RuntimeError" in message and len(message) <= 512
    assert marker == TRUNCATED


def test_worker_limits_geometry_issues(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake_ifcopenshell(monkeypatch, accept_all)
    path = save(tmp_path, make_ifc())
    digest = sha256(path.read_bytes()).hexdigest()
    verification = VerificationReport(digest, False, 0, (LONG_MESSAGE,) * 1000, {})
    monkeypatch.setattr(verify_worker, "_read_expected", lambda path: ())
    monkeypatch.setattr(verify_worker, "verify_ifc", lambda *a, **kw: verification)

    report = verify_worker._verify(path, digest, tmp_path / "expected.json")

    assert not report.moscow_content_verified and not report.verification_ok
    assert report.issues[-1] == TRUNCATED
    assert max(map(len, report.issues)) <= 512
    assert len(json.dumps(asdict(report)).encode()) <= 64 * 1024


def _runner_args(
    monkeypatch: pytest.MonkeyPatch, out: Path, report: WorkerReport
) -> list[str]:
    monkeypatch.setattr(run_verify_worker, "_load_modules", lambda: None)
    monkeypatch.setattr(verify_worker, "_verify", lambda *args: report)
    return [
        "--ifc",
        str(out.with_suffix(".ifc")),
        "--sha256",
        report.ifc_sha256,
        "--out-json",
        str(out),
    ]


@pytest.mark.parametrize("failure", ["write", "short_write", "replace"])
def test_json_failure_keeps_old_report(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    failure: str,
) -> None:
    out = tmp_path / "report.json"
    out.write_bytes(b"old")
    args = _runner_args(monkeypatch, out, REPORT)
    if failure != "replace":

        @contextmanager
        def broken_file(**kwargs: object) -> Iterator[BinaryIO]:
            with NamedTemporaryFile(dir=tmp_path, delete_on_close=False) as temporary:
                write = temporary.write

                def fail_write(data: bytes) -> int:
                    written = write(data[:10])
                    if failure == "short_write":
                        return written
                    raise OSError("сбой записи")

                monkeypatch.setattr(temporary, "write", fail_write)
                yield temporary

        monkeypatch.setattr(verify_worker, "NamedTemporaryFile", broken_file)
    else:

        def fail_replace(source: str, target: Path) -> None:
            assert Path(source).parent == target.parent == tmp_path
            assert target == out and Path(source) != out
            raise OSError("сбой замены")

        monkeypatch.setattr(os, "replace", fail_replace)

    assert run_verify_worker.run_verify_worker_cli(args) == 2
    captured = capsys.readouterr()
    assert not captured.out and "OSError" in captured.err
    assert out.read_bytes() == b"old"
    assert list(tmp_path.iterdir()) == [out]


@pytest.mark.parametrize("option", ["--ifc", "--expected-json", "--html-out"])
def test_json_path_must_be_distinct(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, option: str
) -> None:
    out = tmp_path / "report.json"
    out.write_bytes(b"old")
    args = _runner_args(monkeypatch, out, REPORT)
    if option == "--ifc":
        args[1] = str(out)
    else:
        args.extend([option, str(out)])
    assert run_verify_worker.run_verify_worker_cli(args) == 2
    assert out.read_bytes() == b"old"


@pytest.mark.parametrize(
    ("report", "code"),
    [
        (REPORT, 0),
        (replace(REPORT, verification_ok=None), 0),
        (replace(REPORT, moscow_content_verified=False), 1),
        (replace(REPORT, verification_ok=False), 1),
        (replace(REPORT, issues=("ошибка",)), 1),
        (replace(REPORT, moscow_schema_issues=("ошибка",)), 1),
        (replace(REPORT, moscow_disallowed_entities=("IFCPOLYLINE",)), 1),
    ],
)
def test_runner_code_matches_report(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    report: WorkerReport,
    code: int,
) -> None:
    out = tmp_path / "subdir" / "report.json"
    args = _runner_args(monkeypatch, out, report)
    assert run_verify_worker.run_verify_worker_cli(args) == code
    assert out.read_text(encoding="utf-8") == capsys.readouterr().out
    assert (
        json.loads(out.read_bytes())["moscow_content_verified"]
        is report.moscow_content_verified
    )
    assert list(out.parent.iterdir()) == [out]


@pytest.fixture
def api(monkeypatch: pytest.MonkeyPatch) -> None:
    # Минимальный контур IFC в CI не устанавливает зависимости приложения.
    pytest.importorskip("sqlalchemy")
    monkeypatch.syspath_prepend(
        str(Path(__file__).resolve().parents[2] / "apps" / "api")
    )


def test_legacy_diagnostics_are_bounded_in_payload(api: None, tmp_path: Path) -> None:
    from app.cad_worker.ifc_verify_handler import _summary

    html = tmp_path / "report.html"
    html.write_bytes(b"report")
    data = asdict(REPORT)
    del data["model_inventory"]
    data.update(
        moscow_content_verified=False,
        moscow_entities_ok=False,
        moscow_schema_issues=[LONG_MESSAGE] * 4,
        moscow_disallowed_entities=["IFC" + "X" * 1000] * 100,
        issues=[LONG_MESSAGE] * 100,
    )
    summary = _summary(1, json.dumps(data).encode(), REPORT.ifc_sha256, html)
    assert summary["moscow_content_verified"] is False
    assert summary["moscow_entities_ok"] is False
    assert summary["moscow_schema_ok"] is False
    assert summary["submission_ready"] is False
    for key, limit in (
        ("issues", 512),
        ("schema_issues", 512),
        ("disallowed_entities", 128),
    ):
        messages = summary[key]
        assert isinstance(messages, list) and messages[-1] == TRUNCATED
        assert max(map(len, messages)) <= limit
    assert len(json.dumps(summary).encode()) <= 64 * 1024


def test_worker_report_accepts_old_and_new_inventory(api: None) -> None:
    from app.cad_worker.ifc_verify_handler import _WorkerReport

    data = asdict(REPORT)
    del data["model_inventory"]
    old = _WorkerReport.model_validate_json(json.dumps(data), strict=True)
    assert old.model_inventory == []
    data["model_inventory"] = [["IfcSlab", 3]]
    new = _WorkerReport.model_validate_json(json.dumps(data), strict=True)
    assert new.model_inventory == [("IfcSlab", 3)]


@pytest.mark.parametrize(
    "inventory",
    [
        123,
        [["IfcSlab", -1]],
        [["IfcSlab", True]],
        [["IfcSlab", "3"]],
        [[3, 2]],
        [["IfcSlab", 1]] * 65,
    ],
)
def test_worker_report_rejects_bad_inventory(api: None, inventory: object) -> None:
    from app.cad_worker.ifc_verify_handler import _WorkerReport

    data = asdict(REPORT) | {"model_inventory": inventory}
    with pytest.raises(ValidationError, match="model_inventory"):
        _WorkerReport.model_validate_json(json.dumps(data), strict=True)
