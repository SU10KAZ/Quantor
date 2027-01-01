"""Протокол изолированного исполнителя. Только синтетическая плита и таблица."""

import hashlib
import json
import os
import signal
import subprocess
import sys
import threading
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
from pathlib import Path
from unittest.mock import patch

import pytest

from tools.ifc_structural import REBAR_LEGAL_DISCLAIMER, worker_http
from tools.ifc_structural.structural_worker import MAX_API_MODE_B_ROWS

_RUNNER = (
    Path(__file__).resolve().parents[2]
    / "tools"
    / "ifc_structural"
    / "run_structural_worker.py"
)
_COMMON: dict[str, object] = {
    "provenance": {"revision_id": "r1", "masks_job_id": "j1", "slab_global_id": "s1"},
    "slab": {"h_mm": 200, "a_mm": 35, "concrete_grade": "B30", "steel_grade": "A500C"},
    "provided_rebar": {"x_top": 800, "y_top": 800, "x_bot": 800, "y_bot": 800},
}
_CSV = "element_id,x,y,area_m2,mx,my,mxy\nКЭ1,1,0,2,30,10,-5\n"
_MODE_B: dict[str, object] = {
    **_COMMON,
    "mode": "mode_b_import",
    "metadata": {
        "software": "LIRA-SAPR",
        "software_version": "2025.1",
        "moment_unit": "kNm/m",
        "coord_unit": "m",
        "sign_convention": "Растяжение снизу положительно",
        "local_axes": "X вправо, Y вверх",
        "load_combination": "РСУ1",
        "includes_gamma_f": True,
    },
    "file_format": "csv",
    "table_text": _CSV,
}


def _mode_a(**changes: object) -> dict[str, object]:
    return {
        **_COMMON,
        "mode": "mode_a_mitc4",
        "plate": {
            "mesh": {"lx_m": 6, "ly_m": 6, "nx": 5, "ny": 5},
            "boundary": "simple",
            "supports": [
                {
                    "support_id": "w",
                    "kind": "wall",
                    "segment_or_polygon_m": [[0, 0], [6, 0]],
                }
            ],
            "span_l_m": 6,
            "thickness_m": 0.2,
            "e_modulus_kpa": 30000000,
            "nu": 0.2,
            "load_q_kpa": 10,
            **changes,
        },
    }


def _unfactored(**changes: object) -> dict[str, object]:
    metadata = _MODE_B["metadata"]
    assert isinstance(metadata, dict)
    return {
        **_MODE_B,
        "metadata": {**metadata, "includes_gamma_f": False},
        **changes,
    }


def _run(
    tmp_path: Path,
    case: dict[str, object],
    *args: str,
    interpreter: tuple[str, ...] = (),
    output: str = "out.json",
) -> subprocess.CompletedProcess[str]:
    raw = json.dumps(case, ensure_ascii=False).encode()
    (tmp_path / "in.json").write_bytes(raw)
    result = subprocess.run(
        [
            sys.executable,
            "-I",
            *interpreter,
            str(_RUNNER),
            "--input",
            "in.json",
            "--sha256",
            hashlib.sha256(raw).hexdigest(),
            "--output-file",
            output,
            *args,
        ],
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=False,
        timeout=40,
    )
    assert result.stdout == ""
    return result


def test_self_check_without_packages() -> None:
    result = subprocess.run(
        [sys.executable, "-I", "-S", str(_RUNNER), "--self-check"],
        capture_output=True,
        check=False,
        timeout=10,
    )
    assert result.returncode == 0, result.stderr
    assert not result.stdout


def test_stdlib_import_with_noisy_worker(tmp_path: Path) -> None:
    # -S исключает site-packages. Имитируем вывод Python и нативной библиотеки.
    wrapper = """
import os, runpy, sys
from pathlib import Path
sys.argv.pop(0)
sys.path.insert(0, str(Path(sys.argv[0]).parents[2]))
from tools.ifc_structural import structural_worker
original = structural_worker.run_audit
def noisy(*args, **kwargs):
    print("solver warning")
    os.write(1, b"native warning")
    result = original(*args, **kwargs)
    for name in ("numpy", "scipy", "tools.ifc_structural.mesher",
                 "tools.ifc_structural.mitc4_solver"):
        assert name not in sys.modules
    return result
structural_worker.run_audit = noisy
runpy.run_path(sys.argv[0], run_name="__main__")
"""
    result = _run(tmp_path, _MODE_B, interpreter=("-S", "-c", wrapper))
    assert result.returncode == 0, result.stderr
    report = json.loads((tmp_path / "out.json").read_text(encoding="utf-8"))
    assert report["submission_ready"] is False
    assert report["source_sha256"] == hashlib.sha256(_CSV.encode()).hexdigest()
    assert report["summary"]["counts"]["green"] == 4
    assert report["worker_exit_code"] == 0


@pytest.mark.parametrize(
    "changes", [{"apply_gamma_f": 1.2}, {"table_text": _CSV.replace("КЭ1", "=CMD")}]
)
def test_rejected_import(tmp_path: Path, changes: dict[str, object]) -> None:
    result = _run(tmp_path, {**_MODE_B, **changes}, interpreter=("-S",))
    assert result.returncode == 1, result.stderr
    report = json.loads((tmp_path / "out.json").read_text(encoding="utf-8"))
    assert report["status"] == "IMPORT_REJECTED"
    assert report["applied_gamma_f"] == 1.0
    assert report["applied_gamma_b"] == 0.9
    assert report["applied_a_mm"] == 35
    assert report["issues"]
    assert report["summary"]["counts"]["green"] == 0
    assert report["cells"] == []


def test_scad_envelope_and_per_element_rebar(tmp_path: Path) -> None:
    metadata = _MODE_B["metadata"]
    assert isinstance(metadata, dict)
    case: dict[str, object] = {
        **_MODE_B,
        "metadata": {**metadata, "software": "SCAD++"},
        "provided_rebar": {"A": _COMMON["provided_rebar"]},
        "table_text": (
            "element_id,x,y,area_m2,mx,my,mxy,load_combination\n"
            "A,1,0,2,10,0,0,1\n"
            "A,1,0,2,-70,0,1,2\n"
        ),
    }
    result = _run(tmp_path, case, interpreter=("-S",))
    assert result.returncode == 0, result.stderr
    report = json.loads((tmp_path / "out.json").read_text(encoding="utf-8"))
    assert report["summary"]["total_cells"] == 4
    assert [c["cell_id"] for c in report["cells"] if c["status"] == "red"] == [
        "A:x_top"
    ]


def test_sha_before_json(tmp_path: Path) -> None:
    (tmp_path / "broken.json").write_bytes(b"{")
    result = subprocess.run(
        [
            sys.executable,
            "-I",
            str(_RUNNER),
            "--input",
            "broken.json",
            "--sha256",
            "0" * 64,
            "--output-file",
            "out.json",
        ],
        cwd=tmp_path,
        text=True,
        capture_output=True,
        check=False,
        timeout=10,
    )
    assert result.returncode == 2
    assert "SHA-256" in result.stderr
    assert not result.stdout
    assert not (tmp_path / "out.json").exists()


def test_cannot_overwrite_input(tmp_path: Path) -> None:
    result = _run(tmp_path, _MODE_B, output="./in.json")
    assert result.returncode == 2
    assert json.loads((tmp_path / "in.json").read_text(encoding="utf-8")) == _MODE_B


def test_mode_a_without_solver_is_a_worker_error(tmp_path: Path) -> None:
    result = _run(tmp_path, _mode_a(), interpreter=("-S",))
    assert result.returncode == 2
    assert result.stderr
    assert not (tmp_path / "out.json").exists()


@pytest.mark.skipif(sys.platform == "win32", reason="Ограничения POSIX")
@pytest.mark.parametrize("action", ["os._exit(1)", "time.sleep(10)"])
def test_native_failure_is_not_a_domain_rejection(tmp_path: Path, action: str) -> None:
    wrapper = f"""
import os, runpy, sys, time
from pathlib import Path
sys.argv.pop(0)
sys.path.insert(0, str(Path(sys.argv[0]).parents[2]))
from tools.ifc_structural import structural_worker
structural_worker.run_audit = lambda *args, **kwargs: {action}
runpy.run_path(sys.argv[0], run_name="__main__")
"""
    result = _run(
        tmp_path, _mode_a(), "--timeout-s", "1", interpreter=("-S", "-c", wrapper)
    )
    assert result.returncode == 2
    assert result.stderr
    assert not (tmp_path / "out.json").exists()


@pytest.mark.parametrize(
    ("changes", "status"),
    [
        ({}, "OK"),
        ({"supports": []}, "HOLD"),
        ({"load_q_kpa": 2000}, "OUT_OF_LINEAR_RANGE"),
    ],
)
def test_mode_a(tmp_path: Path, changes: dict[str, object], status: str) -> None:
    result = _run(tmp_path, _mode_a(**changes))
    assert result.returncode == (0 if status == "OK" else 1), result.stderr
    report = json.loads((tmp_path / "out.json").read_text(encoding="utf-8"))
    assert report["submission_ready"] is False
    assert report["status"] == status
    assert report["applied_gamma_f"] == 1.0
    assert report["applied_gamma_b"] == 0.9
    assert report["applied_a_mm"] == 35
    assert report["worker_exit_code"] == result.returncode
    assert len(report["cells"]) == 100
    if status == "OK":
        assert report["summary"]["counts"]["grey"] == 0
    else:
        assert report["issues"]
        assert all(c["status"] == "grey" for c in report["cells"])
        assert all(c["as_req_mm2_per_m"] is None for c in report["cells"])


@pytest.mark.parametrize("extra_x", [[], [1, 2, 3]])
def test_node_limit_before_solve(tmp_path: Path, extra_x: list[int]) -> None:
    mesh = {"nx": 5, "ny": 5, "lx_m": 6, "ly_m": 6, "extra_x": extra_x}
    limit = 36 if extra_x else 35
    result = _run(tmp_path, _mode_a(mesh=mesh), "--max-nodes", str(limit))
    assert result.returncode == 2
    assert "max_nodes" in result.stderr
    assert not (tmp_path / "out.json").exists()


@pytest.mark.parametrize(
    "changes",
    [
        {},
        {"apply_gamma_f": 0.9},
        {"apply_gamma_f": 2.1},
        {"apply_gamma_f": True},
    ],
)
def test_unfactored_requires_gamma(tmp_path: Path, changes: dict[str, object]) -> None:
    result = _run(tmp_path, _unfactored(**changes))
    assert result.returncode == 1, result.stderr
    report = json.loads((tmp_path / "out.json").read_bytes())
    assert report["status"] == "IMPORT_REJECTED"
    assert "apply_gamma_f" in report["issues"][0]
    assert not report["cells"]


def test_excessive_gamma_b(tmp_path: Path) -> None:
    slab = _MODE_B["slab"]
    assert isinstance(slab, dict)
    result = _run(tmp_path, {**_MODE_B, "slab": {**slab, "gamma_b": 1.1}})
    assert result.returncode == 2
    assert "gamma_b" in result.stderr
    assert not (tmp_path / "out.json").exists()


def test_api_row_limit(tmp_path: Path) -> None:
    text = _CSV.splitlines()[0] + "\n"
    text += "".join(f"{i},0,0,1,0,0,0\n" for i in range(MAX_API_MODE_B_ROWS + 1))
    result = _run(tmp_path, {**_MODE_B, "table_text": text})
    assert result.returncode == 1, result.stderr
    report = json.loads((tmp_path / "out.json").read_bytes())
    assert "50000" in report["issues"][0]
    assert report["cells"] == []


@pytest.fixture
def worker_port() -> Iterator[int]:
    with worker_http.create_worker_server() as server:
        thread = threading.Thread(target=server.serve_forever, args=(0.01,))
        thread.start()
        try:
            yield server.server_port
        finally:
            server.shutdown()
            thread.join()


def _request(
    port: int, data: bytes | None = None, headers: dict[str, str] | None = None
) -> tuple[int, dict[str, object]]:
    connection = HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        if data is None:
            connection.request("GET", "/health")
        else:
            connection.request("POST", "/audit", data, headers or {})
        response = connection.getresponse()
        return response.status, json.loads(response.read())
    finally:
        connection.close()


def test_http_audit_isolated(worker_port: int) -> None:
    assert _request(worker_port) == (200, {"ok": True})
    slab = _MODE_B["slab"]
    assert isinstance(slab, dict)
    case = _unfactored(apply_gamma_f=1.2, slab={**slab, "gamma_b": 0.85, "a_mm": 40})
    headers = {
        "X-Structural-Timeout-S": "8",
        "X-Structural-Memory-Mb": "384",
        "X-Structural-Max-Nodes": "1234",
    }
    with (
        patch.object(subprocess, "Popen", wraps=subprocess.Popen) as launch,
        patch.object(os, "killpg", wraps=os.killpg) as kill,
    ):
        status, report = _request(worker_port, json.dumps(case).encode(), headers)
    assert status == 200
    assert report["worker_exit_code"] == 0
    assert report["submission_ready"] is False
    assert report["legal_disclaimer"] == REBAR_LEGAL_DISCLAIMER
    assert report["applied_gamma_f"] == 1.2
    assert report["applied_gamma_b"] == 0.85
    assert report["applied_a_mm"] == 40
    launch.assert_called_once()
    command = launch.call_args.args[0]
    assert command[:3] == [sys.executable, "-I", str(_RUNNER)]
    assert command[-6:] == [
        "--memory-mb",
        "384",
        "--timeout-s",
        "8",
        "--max-nodes",
        "1234",
    ]
    assert launch.call_args.kwargs["start_new_session"] is True
    assert launch.call_args.kwargs["cwd"] == _RUNNER.parents[2]
    assert "PYTHONPATH" not in launch.call_args.kwargs["env"]
    assert not Path(command[4]).parent.exists()
    kill.assert_called_once()
    assert kill.call_args.args[1] == signal.SIGKILL


def test_http_rejection_is_a_report(worker_port: int) -> None:
    case = _unfactored(apply_gamma_f=1.3, table_text="bad")
    status, report = _request(worker_port, json.dumps(case).encode())
    assert status == 200
    assert report["worker_exit_code"] == 1
    assert report["status"] == "IMPORT_REJECTED"
    assert report["applied_gamma_f"] == 1.3
    assert report["cells"] == []


def test_http_size_limits(worker_port: int, monkeypatch: pytest.MonkeyPatch) -> None:
    with patch.object(subprocess, "Popen") as launch:
        status, _ = _request(worker_port, b" " * (4 * 1024 * 1024 + 1))
        assert status == 413
        launch.assert_not_called()
    monkeypatch.setattr(worker_http, "MAX_REPORT_BYTES", 100)
    status, error = _request(worker_port, json.dumps(_MODE_B).encode())
    assert status == 503
    assert set(error) == {"detail"}


def test_http_busy(worker_port: int, monkeypatch: pytest.MonkeyPatch) -> None:
    started, release = threading.Event(), threading.Event()
    original = worker_http._run_worker

    def delayed(data: bytes, limits: worker_http._Limits) -> bytes:
        started.set()
        assert release.wait(10)
        return original(data, limits)

    monkeypatch.setattr(worker_http, "_run_worker", delayed)
    data = json.dumps(_MODE_B).encode()
    with ThreadPoolExecutor(max_workers=1) as pool:
        first = pool.submit(_request, worker_port, data)
        try:
            assert started.wait(5)
            assert _request(worker_port, data) == (503, {"detail": "Исполнитель занят"})
            assert _request(worker_port) == (200, {"ok": True})
        finally:
            release.set()
        assert first.result()[0] == 200


@pytest.mark.parametrize("timeout", [False, True])
def test_http_always_kills_group(worker_port: int, timeout: bool) -> None:
    with (
        patch.object(subprocess, "Popen") as launch,
        patch.object(os, "killpg", side_effect=ProcessLookupError) as kill,
    ):
        proc = launch.return_value.__enter__.return_value
        proc.pid = 1234
        proc.wait.return_value = 2
        if timeout:
            proc.wait.side_effect = subprocess.TimeoutExpired("/private/path", 1)
        status, error = _request(worker_port, json.dumps(_MODE_B).encode())
        kill.assert_called_once_with(proc.pid, signal.SIGKILL)
    assert status == 503
    assert set(error) == {"detail"}
    assert "/" not in str(error)
    assert "Traceback" not in str(error)
