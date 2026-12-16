"""Юнит-тесты ИИ-калибровщика профиля стиля тома КР (`volume_profile.v1`)."""

from __future__ import annotations

import asyncio
import io
import json
import tarfile
import uuid
from pathlib import Path
from typing import Any

import pytest

from app.cad_worker import monolith_ai_calibrate
from tests.conftest import clean_settings


def _valid_profile(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "schema": monolith_ai_calibrate.VOLUME_PROFILE_SCHEMA,
        "name": "kr_tom_1",
        "source": "ai_calibrated",
        "overrides": {
            "axis_letters": "АБВГДЕ",
            "slab_pens_primary": [0.5, 0.7],
            "label_t_regex": r"^h=(\d{2,4})$",
        },
        "hints": {
            "hatch_target_angle_deg": 45.0,
            "hatch_target_pen_pt": 0.18,
        },
    }
    base.update(overrides)
    return base


def test_validate_volume_profile_candidate_accepts_valid_and_normalizes() -> None:
    result = monolith_ai_calibrate.validate_volume_profile_candidate(
        _valid_profile(), fallback_name="fallback_vol"
    )
    assert result["schema"] == "cad_monolith.volume_profile.v1"
    assert result["name"] == "kr_tom_1"
    assert result["source"] == "ai_calibrated"
    assert result["overrides"]["axis_letters"] == "АБВГДЕ"
    assert result["hints"] == {
        "hatch_target_angle_deg": 45.0,
        "hatch_target_pen_pt": 0.18,
    }

    # Пропущенный или пустой name -> fallback_name; None в hints пропускается.
    minimal = {
        "schema": monolith_ai_calibrate.VOLUME_PROFILE_SCHEMA,
        "name": "   ",
        "source": "auto_probe",
        "overrides": {},
        "hints": {"hatch_target_angle_deg": None},
    }
    norm = monolith_ai_calibrate.validate_volume_profile_candidate(
        minimal, fallback_name="volume_fallback"
    )
    assert norm["name"] == "volume_fallback"
    assert norm["hints"] == {}


@pytest.mark.parametrize(
    "bad_payload",
    [
        "not_a_dict",
        {"schema": "wrong.v0", "name": "x", "source": "ai_calibrated"},
        {"schema": monolith_ai_calibrate.VOLUME_PROFILE_SCHEMA, "name": "", "source": "manual"},
        {
            "schema": monolith_ai_calibrate.VOLUME_PROFILE_SCHEMA,
            "name": "x",
            "source": "unknown_src",
        },
        _valid_profile(overrides={"forbidden_geometry_param": 123}),
        _valid_profile(overrides={"label_t_regex": "[unclosed_regex"}),
        _valid_profile(overrides={"axis_letters": "АБ\x00В"}),
        _valid_profile(overrides={"slab_pens_primary": [float("nan")]}),
        _valid_profile(overrides={"slab_pens_primary": 0.5}),
        _valid_profile(overrides={"axis_digit_max": "24"}),
        _valid_profile(overrides={"axis_digit_max": 0}),
        _valid_profile(overrides={"title_kind": {}}),
        _valid_profile(overrides={"title_kind": {"x": 1}}),
        _valid_profile(hints={"unknown_hint": 1.0}),
        _valid_profile(hints={"slab_gray_min": 231, "slab_gray_max": 200}),
        _valid_profile(hints={"slab_gray_max": 255}),
        _valid_profile(hints={"slab_chroma": 1.5}),
        _valid_profile(hints={"hatch_target_angle_deg": True}),
        _valid_profile(hints={"hatch_target_angle_deg": float("inf")}),
    ],
)
def test_validate_volume_profile_candidate_rejects_invalid(bad_payload: object) -> None:
    with pytest.raises(ValueError):
        monolith_ai_calibrate.validate_volume_profile_candidate(bad_payload, fallback_name="")


def test_build_calibrate_tar_includes_expected_files_and_caps_previews(tmp_path: Path) -> None:
    probe = tmp_path / "volume_probe.json"
    draft = tmp_path / "volume_profile.draft.json"
    prompt = tmp_path / "ai_calibrate_prompt.txt"
    probe.write_text(json.dumps({"sample_pages": [1, 2, 3]}), encoding="utf-8")
    draft.write_text(json.dumps(_valid_profile(source="auto_probe")), encoding="utf-8")
    prompt.write_text("Базовый промт генератора", encoding="utf-8")

    previews: list[Path] = []
    for p in (1, 2, 3, 4):
        img = tmp_path / f"preview_p{p}.png"
        img.write_bytes(b"\x89PNG\r\n\x1a\n" + str(p).encode())
        previews.append(img)

    raw_tar = monolith_ai_calibrate.build_calibrate_tar(
        probe,
        draft,
        prompt,
        previews,
        {"pages": {"1": {"plan_regions_norm": [[0.1, 0.1, 0.8, 0.8]], "legend_notes": ["B25"]}}},
        fallback_name="kr_tom_1",
    )
    with tarfile.open(fileobj=io.BytesIO(raw_tar), mode="r") as archive:
        names = set(archive.getnames())
        prompt_member = archive.extractfile("prompt.txt")
        assert prompt_member is not None
        prompt_text = prompt_member.read().decode("utf-8")

    # Максимум 3 превью (preview_p4.png отброшен).
    assert names == {
        "volume_probe.json",
        "volume_profile.draft.json",
        "regions_context.json",
        "preview_p1.png",
        "preview_p2.png",
        "preview_p3.png",
        "prompt.txt",
        "schema.json",
    }
    assert "regions_context.json" in prompt_text
    assert "НЕ вычисляй физические величины" in prompt_text
    assert "Базовый промт генератора" in prompt_text


async def test_run_monolith_ai_calibrate_returns_none_without_ssh(tmp_path: Path) -> None:
    probe = tmp_path / "volume_probe.json"
    draft = tmp_path / "volume_profile.draft.json"
    prompt = tmp_path / "ai_calibrate_prompt.txt"
    probe.write_text("{}", encoding="utf-8")
    draft.write_text(json.dumps(_valid_profile(source="auto_probe")), encoding="utf-8")
    prompt.write_text("prompt", encoding="utf-8")

    res = await monolith_ai_calibrate.run_monolith_ai_calibrate(
        probe,
        draft,
        prompt,
        [],
        {},
        project_id=uuid.uuid4(),
        settings=clean_settings(cad_review_ssh_config=""),
    )
    assert res is None


class _FakeSubprocess:
    def __init__(self, *, returncode: int, stdout: bytes, stderr: bytes = b"") -> None:
        self.returncode = returncode
        self._stdout = stdout
        self._stderr = stderr

    async def communicate(self, input_bytes: bytes | None = None) -> tuple[bytes, bytes]:
        _ = input_bytes
        return self._stdout, self._stderr

    def kill(self) -> None:
        return None

    async def wait(self) -> int:
        return self.returncode


async def test_run_monolith_ai_calibrate_success_and_safe_fallbacks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    probe = tmp_path / "volume_probe.json"
    draft = tmp_path / "volume_profile.draft.json"
    prompt = tmp_path / "ai_calibrate_prompt.txt"
    probe.write_text(json.dumps({"sample_pages": [1]}), encoding="utf-8")
    draft.write_text(json.dumps(_valid_profile(source="auto_probe")), encoding="utf-8")
    prompt.write_text("base", encoding="utf-8")
    settings = clean_settings(cad_review_ssh_config=str(tmp_path / "ssh_cfg"))

    # 1. Валидный ответ Claude CLI -> ai_calibrated профиль.
    ok_payload = json.dumps(_valid_profile(source="ai_calibrated")).encode("utf-8")

    async def fake_exec_ok(*argv: object, **kwargs: object) -> _FakeSubprocess:
        _ = (argv, kwargs)
        return _FakeSubprocess(returncode=0, stdout=ok_payload)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec_ok)
    calibrated = await monolith_ai_calibrate.run_monolith_ai_calibrate(
        probe, draft, prompt, [], {}, project_id=uuid.uuid4(), settings=settings
    )
    assert calibrated is not None
    assert calibrated["source"] == "ai_calibrated"
    assert calibrated["overrides"]["axis_letters"] == "АБВГДЕ"

    # 2. Неизвестный ключ от LLM -> безопасный fallback (None, не исключение).
    bad_key_payload = json.dumps(_valid_profile(overrides={"illegal_key": 42})).encode("utf-8")

    async def fake_exec_bad_key(*argv: object, **kwargs: object) -> _FakeSubprocess:
        _ = (argv, kwargs)
        return _FakeSubprocess(returncode=0, stdout=bad_key_payload)

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec_bad_key)
    assert (
        await monolith_ai_calibrate.run_monolith_ai_calibrate(
            probe, draft, prompt, [], {}, project_id=uuid.uuid4(), settings=settings
        )
        is None
    )

    # 3. Ошибка SSH (exit code 255) -> безопасный fallback (None).
    async def fake_exec_ssh_fail(*argv: object, **kwargs: object) -> _FakeSubprocess:
        _ = (argv, kwargs)
        return _FakeSubprocess(returncode=255, stdout=b"", stderr=b"ssh failed")

    monkeypatch.setattr(asyncio, "create_subprocess_exec", fake_exec_ssh_fail)
    assert (
        await monolith_ai_calibrate.run_monolith_ai_calibrate(
            probe, draft, prompt, [], {}, project_id=uuid.uuid4(), settings=settings
        )
        is None
    )
