"""ИИ-калибровщик профиля стиля тома КР (`volume_profile.v1`) для `cad_monolith`.

Модуль не импортирует PyMuPDF/Pillow/Shapely: векторный зонд и превью опорных листов
готовит генератор `run_monolith.py --calibrate` в изолированном подпроцессе. ИИ подбирает
только ключи из белого списка `PROFILE_ALLOWED_KEYS` и опциональные подсказки из
`PROFILE_OPTIONAL_HINTS`; физические величины (метры, площади, объёмы) модель не считает.
"""

from __future__ import annotations

import asyncio
import contextlib
import io
import json
import math
import re
import shlex
import tarfile
import uuid
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Final

from app.cad_worker import monolith_ai_review
from app.core.config import Settings
from app.core.logging import get_logger

log = get_logger(__name__)

VOLUME_PROFILE_SCHEMA: Final = "cad_monolith.volume_profile.v1"

# Синхронизировано с CAD_engine/generators/cad_monolith/cad_monolith/profile.py.
PROFILE_ALLOWED_KEYS: Final[frozenset[str]] = frozenset(
    {
        # Оси и окно плана
        "axis_letters",
        "axis_digit_max",
        "axis_digit_row_min",
        "axis_letter_col_min",
        "plan_window_left_pt",
        "plan_window_right_letters_pt",
        "plan_window_right_digits_pt",
        "plan_window_bottom_pt",
        "two_plans_gap_pt",
        # Заголовки и подписи
        "title_regex",
        "title_kind",
        "title_elev_regex",
        "label_t_regex",
        "label_concrete_regex",
        # Вертикали: штриховка и контур
        "hatch_len_max_pt",
        "hatch_pen_max",
        "hatch_angle_tol_deg",
        # Плиты: перья контура
        "slab_pens_primary",
        "slab_pens_secondary",
        "slab_pen_probe_len_pt",
    }
)

PROFILE_OPTIONAL_HINTS: Final[frozenset[str]] = frozenset(
    {
        "hatch_target_angle_deg",
        "hatch_target_pen_pt",
        "slab_gray_min",
        "slab_gray_max",
        "slab_chroma",
    }
)

_ALLOWED_SOURCES: Final[frozenset[str]] = frozenset({"ai_calibrated", "auto_probe", "manual"})
_REGEX_KEYS: Final[frozenset[str]] = frozenset(
    {"title_regex", "title_elev_regex", "label_t_regex", "label_concrete_regex"}
)
_PREVIEW_NAME_RE: Final = re.compile(r"^preview_p[0-9]{1,5}\.png$")
_MODEL_NAME_RE: Final = re.compile(r"^[a-z0-9][a-z0-9.-]{0,63}$")
_SSH_HOST: Final = "kg_claude"
_MAX_TAR_MEMBER_BYTES: Final = 32 * 1024 * 1024
_MAX_RESPONSE_BYTES: Final = 256 * 1024
_MAX_PREVIEWS: Final = 3
_MAX_BASE_PROMPT_CHARS: Final = 16000

_REMOTE_CALIBRATE_SCRIPT: Final = """
import json, os, re, shutil, subprocess, sys, tarfile, tempfile
from pathlib import Path

timeout = int(sys.argv[1])
model = sys.argv[2]
if not re.fullmatch(r"[a-z0-9][a-z0-9.-]{0,63}", model):
    sys.exit("Invalid model name")
required = {
    "volume_probe.json",
    "volume_profile.draft.json",
    "regions_context.json",
    "prompt.txt",
    "schema.json",
}
preview_re = re.compile(r"^preview_p[0-9]{1,5}\\.png$")
with tempfile.TemporaryDirectory(prefix="quantor-monolith-cal-") as directory:
    root = Path(directory)
    seen = set()
    previews = 0
    with tarfile.open(fileobj=sys.stdin.buffer, mode="r|") as archive:
        for member in archive:
            name = member.name
            is_preview = bool(preview_re.fullmatch(name))
            if (
                (name not in required and not is_preview)
                or name in seen
                or not member.isfile()
                or member.size > 32 * 1024 * 1024
            ):
                sys.exit("Invalid calibration package")
            if is_preview:
                previews += 1
                if previews > 3:
                    sys.exit("Too many previews")
            seen.add(name)
            extracted = archive.extractfile(member)
            if extracted is None:
                sys.exit("Invalid calibration package")
            with (root / name).open("xb") as target:
                shutil.copyfileobj(extracted, target)
    if not required.issubset(seen):
        sys.exit("Incomplete calibration package")
    env = os.environ.copy()
    env["CLAUDE_CODE_DISABLE_ADVISOR_TOOL"] = "1"
    home = Path.home()
    env["PATH"] = os.pathsep.join([str(home / ".local/bin"), env["PATH"]])
    schema = (root / "schema.json").read_text(encoding="utf-8")
    try:
        with (root / "prompt.txt").open("rb") as prompt, (root / "answer.json").open("wb") as out:
            completed = subprocess.run(
                [
                    shutil.which("claude", path=env["PATH"]) or "claude",
                    "-p",
                    "--model",
                    model,
                    "--setting-sources",
                    "",
                    "--strict-mcp-config",
                    "--disable-slash-commands",
                    "--no-session-persistence",
                    "--output-format",
                    "json",
                    "--json-schema",
                    schema,
                    "--allowed-tools",
                    "Read",
                    "--permission-mode",
                    "dontAsk",
                ],
                cwd=root,
                env=env,
                stdin=prompt,
                stdout=out,
                stderr=subprocess.DEVNULL,
                check=False,
                timeout=timeout,
            )
    except subprocess.TimeoutExpired:
        sys.exit(124)
    try:
        with (root / "answer.json").open("rb") as answer:
            data = json.loads(answer.read(4 * 1024 * 1024) or b"{}")
    except ValueError:
        data = {}
    if isinstance(data, list):
        data = next((item for item in reversed(data) if item.get("type") == "result"), {})
    if not isinstance(data, dict):
        data = {}
    if (
        completed.returncode
        or data.get("is_error")
        or not isinstance(data.get("structured_output"), dict)
    ):
        sys.stderr.write(
            json.dumps(
                {
                    "subtype": data.get("subtype"),
                    "is_error": data.get("is_error"),
                    "num_turns": data.get("num_turns"),
                    "duration_ms": data.get("duration_ms"),
                    "result": str(
                        data.get("result") or f"claude exit code {completed.returncode}"
                    )[:500],
                },
                ensure_ascii=False,
            )
            + "\\n"
        )
        sys.exit(3)
    print(json.dumps(data["structured_output"], ensure_ascii=False))
""".strip()


def _validate_json_value(value: object, *, key: str) -> Any:
    """Рекурсивно проверить, что значение override конечное и без NUL-байтов."""
    if value is None:
        raise ValueError(f"ключ {key}: значение не может быть null")
    if isinstance(value, bool):
        return value
    if isinstance(value, int | float):
        if not math.isfinite(value):
            raise ValueError(f"ключ {key}: ожидалось конечное число")
        return value
    if isinstance(value, str):
        if "\x00" in value or not value:
            raise ValueError(f"ключ {key}: ожидалась непустая строка без NUL")
        return value
    if isinstance(value, list):
        if not value:
            raise ValueError(f"ключ {key}: ожидался непустой список")
        return [_validate_json_value(item, key=key) for item in value]
    if isinstance(value, dict):
        cleaned: dict[str, Any] = {}
        for k, v in value.items():
            if not isinstance(k, str) or "\x00" in k or not k:
                raise ValueError(f"ключ {key}: ключи словаря должны быть непустыми строками")
            cleaned[k] = _validate_json_value(v, key=key)
        return cleaned
    raise ValueError(f"ключ {key}: неподдерживаемый тип значения")


_INT_OVERRIDE_KEYS: Final[frozenset[str]] = frozenset(
    {"axis_digit_max", "axis_digit_row_min", "axis_letter_col_min"}
)
_NUMBER_OVERRIDE_KEYS: Final[frozenset[str]] = frozenset(
    {
        "plan_window_left_pt",
        "plan_window_right_letters_pt",
        "plan_window_right_digits_pt",
        "plan_window_bottom_pt",
        "two_plans_gap_pt",
        "hatch_len_max_pt",
        "hatch_pen_max",
        "hatch_angle_tol_deg",
        "slab_pen_probe_len_pt",
    }
)
_STR_OVERRIDE_KEYS: Final[frozenset[str]] = frozenset(
    {
        "axis_letters",
        "title_regex",
        "title_elev_regex",
        "label_t_regex",
        "label_concrete_regex",
    }
)
_NUM_LIST_OVERRIDE_KEYS: Final[frozenset[str]] = frozenset(
    {"slab_pens_primary", "slab_pens_secondary"}
)
_STR_DICT_OVERRIDE_KEYS: Final[frozenset[str]] = frozenset({"title_kind"})


def _validate_override_value(key: str, val: object) -> Any:
    """Проверить значение ключа `overrides` строго по типу из `cad_monolith/profile.py`."""
    cleaned = _validate_json_value(val, key=key)
    if key in _INT_OVERRIDE_KEYS:
        if type(cleaned) is not int or cleaned < 1:
            raise ValueError(f"профиль тома: ключ {key} должен быть целым числом >= 1")
        return cleaned
    if key in _NUMBER_OVERRIDE_KEYS:
        if isinstance(cleaned, bool) or not isinstance(cleaned, int | float) or cleaned <= 0:
            raise ValueError(f"профиль тома: ключ {key} должен быть положительным числом")
        return cleaned
    if key in _STR_OVERRIDE_KEYS:
        if not isinstance(cleaned, str) or not cleaned:
            raise ValueError(f"профиль тома: ключ {key} должен быть непустой строкой")
        if key in _REGEX_KEYS:
            try:
                re.compile(cleaned)
            except re.error as exc:
                raise ValueError(f"профиль тома: неверный regex в {key}: {exc}") from exc
        return cleaned
    if key in _NUM_LIST_OVERRIDE_KEYS:
        if (
            not isinstance(cleaned, list)
            or not cleaned
            or any(
                isinstance(item, bool) or not isinstance(item, int | float) or item <= 0
                for item in cleaned
            )
        ):
            raise ValueError(
                f"профиль тома: ключ {key} должен быть непустым списком положительных чисел"
            )
        return cleaned
    if key in _STR_DICT_OVERRIDE_KEYS:
        if (
            not isinstance(cleaned, dict)
            or not cleaned
            or any(
                not isinstance(k, str) or not isinstance(v, str) or not v
                for k, v in cleaned.items()
            )
        ):
            raise ValueError(
                f"профиль тома: ключ {key} должен быть непустым словарём непустых строк"
            )
        return cleaned
    raise ValueError(f"профиль тома: неизвестный ключ overrides {key!r}")


def _override_key_json_schema(key: str) -> dict[str, Any]:
    if key in _INT_OVERRIDE_KEYS:
        return {"type": "integer", "minimum": 1}
    if key in _NUMBER_OVERRIDE_KEYS:
        return {"type": "number", "exclusiveMinimum": 0}
    if key in _STR_OVERRIDE_KEYS:
        return {"type": "string", "minLength": 1}
    if key in _NUM_LIST_OVERRIDE_KEYS:
        return {
            "type": "array",
            "minItems": 1,
            "items": {"type": "number", "exclusiveMinimum": 0},
        }
    if key in _STR_DICT_OVERRIDE_KEYS:
        return {
            "type": "object",
            "minProperties": 1,
            "additionalProperties": {"type": "string", "minLength": 1},
        }
    return {}


def validate_volume_profile_candidate(raw: object, *, fallback_name: str) -> dict[str, Any]:
    """Проверить и нормализовать профиль `cad_monolith.volume_profile.v1`.

    Отклоняет неизвестные ключи `overrides` и `hints`, несоответствие типов ключей
    контракту `cad_monolith/profile.py`, невалидные регулярные выражения,
    неконечные числа и NUL-байты с исключением `ValueError`.
    """
    if not isinstance(raw, dict):
        raise ValueError("профиль тома: ожидался JSON-объект")
    if raw.get("schema") != VOLUME_PROFILE_SCHEMA:
        raise ValueError(
            f"профиль тома: ожидалась schema={VOLUME_PROFILE_SCHEMA!r}, "
            f"получено {raw.get('schema')!r}"
        )

    raw_name = raw.get("name")
    if raw_name is None:
        name = fallback_name.replace("\x00", "").strip()
    elif isinstance(raw_name, str):
        name = raw_name.replace("\x00", "").strip() or fallback_name.replace("\x00", "").strip()
    else:
        raise ValueError("профиль тома: поле name должно быть строкой")
    if not name:
        raise ValueError("профиль тома: требуется непустое поле name")

    source = raw.get("source")
    if not isinstance(source, str) or source not in _ALLOWED_SOURCES:
        raise ValueError(
            f"профиль тома: неверный source={source!r} "
            "(допустимы ai_calibrated | auto_probe | manual)"
        )

    raw_overrides = raw.get("overrides", {})
    if not isinstance(raw_overrides, dict):
        raise ValueError("профиль тома: overrides должен быть объектом")
    overrides: dict[str, Any] = {}
    for key, val in raw_overrides.items():
        if not isinstance(key, str) or key not in PROFILE_ALLOWED_KEYS:
            raise ValueError(f"профиль тома: неизвестный ключ overrides {key!r}")
        overrides[key] = _validate_override_value(key, val)

    raw_hints = raw.get("hints", {})
    if not isinstance(raw_hints, dict):
        raise ValueError("профиль тома: hints должен быть объектом")
    hints: dict[str, float] = {}
    for key, val in raw_hints.items():
        if not isinstance(key, str) or key not in PROFILE_OPTIONAL_HINTS:
            raise ValueError(f"профиль тома: неизвестная подсказка {key!r}")
        if val is None:
            continue
        if isinstance(val, bool) or not isinstance(val, int | float) or not math.isfinite(val):
            raise ValueError(f"профиль тома: подсказка {key} должна быть конечным числом")
        if key.startswith("slab_") and (not 0 <= val <= 255 or int(val) != val):
            raise ValueError(f"профиль тома: подсказка {key} должна быть целым каналом 0…255")
        hints[key] = float(val)

    if not 0 < hints.get("slab_gray_min", 205) < hints.get("slab_gray_max", 243) < 255:
        raise ValueError("профиль тома: неверный диапазон заливки плиты")
    return {
        "schema": VOLUME_PROFILE_SCHEMA,
        "name": name[:128],
        "source": source,
        "overrides": overrides,
        "hints": hints,
    }


def automatic_hints(draft: dict[str, Any], candidate: dict[str, Any]) -> dict[str, Any] | None:
    """Обогащаем профиль только недостающими числовыми подсказками цвета и штриховки."""
    hints = {**candidate["hints"], **draft["hints"]}
    if hints == draft["hints"] or not (
        0 < hints.get("hatch_target_pen_pt", 1) <= 5
        and 0 <= hints.get("hatch_target_angle_deg", 0) <= 180
    ):
        return None
    return validate_volume_profile_candidate(
        {**draft, "source": "ai_calibrated", "hints": hints}, fallback_name=draft["name"]
    )


def _profile_json_schema() -> dict[str, Any]:
    return {
        "type": "object",
        "additionalProperties": False,
        "required": ["schema", "name", "source", "overrides", "hints"],
        "properties": {
            "schema": {"type": "string", "const": VOLUME_PROFILE_SCHEMA},
            "name": {"type": "string", "minLength": 1, "maxLength": 128},
            "source": {"type": "string", "enum": ["ai_calibrated"]},
            "overrides": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    key: _override_key_json_schema(key) for key in sorted(PROFILE_ALLOWED_KEYS)
                },
            },
            "hints": {
                "type": "object",
                "additionalProperties": False,
                "properties": {
                    key: {"type": ["number", "null"]} for key in sorted(PROFILE_OPTIONAL_HINTS)
                },
            },
        },
    }


def _build_calibration_prompt(
    *, base_prompt_text: str, preview_names: Sequence[str], fallback_name: str
) -> str:
    allowed = ", ".join(sorted(PROFILE_ALLOWED_KEYS))
    hints = ", ".join(sorted(PROFILE_OPTIONAL_HINTS))
    previews_line = (
        ", ".join(preview_names) if preview_names else "нет растровых превью (работай по JSON)"
    )
    parts = [
        "Ты инженер-калибровщик шаблона оформления тома КР (volume_profile.v1) "
        "для детерминированного генератора cad_monolith.",
        "В текущей папке лежат файлы; читай их инструментом Read:",
        "1. volume_probe.json — векторный зонд опорных листов (оси, перья, штриховки, подписи).",
        "2. volume_profile.draft.json — автоматический детерминированный черновик профиля.",
        "3. regions_context.json — рамки планов (plan_regions_norm), зоны исключения и "
        "фрагменты легенд/примечаний (legend_notes) из распознавания листов.",
        f"4. Превью опорных листов: {previews_line}.",
        "",
        "Задача: уточнить и собрать итоговый профиль `cad_monolith.volume_profile.v1` "
        'с `source: "ai_calibrated"`.',
        "Правила:",
        "- НЕ вычисляй физические величины (метры, м², объёмы, толщины в расчёт): их считает "
        "только детерминированный движок.",
        f"- В `overrides` используй ТОЛЬКО ключи из белого списка: {allowed}.",
        f"- В `hints` используй ТОЛЬКО ключи: {hints}.",
        f'- Если имя не очевидно из тома, используй `name: "{fallback_name}"`.',
        "- Оставляй в `overrides` только параметры, которые действительно нужно переопределить "
        "относительно базового params/v1.json (ориентируйся на volume_profile.draft.json).",
    ]
    cleaned_base = base_prompt_text.replace("\x00", "").strip()
    if cleaned_base:
        parts.extend(
            ["", "Дополнительный контекст генератора:", cleaned_base[:_MAX_BASE_PROMPT_CHARS]]
        )
    return "\n".join(parts) + "\n"


def _add_bytes_to_tar(archive: tarfile.TarFile, name: str, data: bytes) -> None:
    if len(data) > _MAX_TAR_MEMBER_BYTES:
        raise ValueError(f"Файл пакета калибровки превышает 32 МиБ: {name}")
    info = tarfile.TarInfo(name=name)
    info.size = len(data)
    archive.addfile(info, io.BytesIO(data))


def _read_checked_file(path: Path, name: str) -> bytes:
    if path.is_symlink() or not path.is_file():
        raise ValueError(f"Файл пакета калибровки недоступен: {name}")
    if path.stat().st_size > _MAX_TAR_MEMBER_BYTES:
        raise ValueError(f"Файл пакета калибровки превышает 32 МиБ: {name}")
    return path.read_bytes()


def build_calibrate_tar(
    probe_path: Path,
    draft_path: Path,
    prompt_path: Path,
    preview_paths: Sequence[Path],
    region_context: Mapping[str, object],
    *,
    fallback_name: str,
) -> bytes:
    """Собрать in-memory tar-архив для ИИ-калибровщика `volume_profile.v1`."""
    probe_bytes = _read_checked_file(probe_path, "volume_probe.json")
    draft_bytes = _read_checked_file(draft_path, "volume_profile.draft.json")
    base_prompt_text = ""
    if prompt_path.is_file() and not prompt_path.is_symlink():
        base_prompt_text = _read_checked_file(prompt_path, prompt_path.name).decode(
            "utf-8", errors="replace"
        )
    regions_bytes = json.dumps(region_context, ensure_ascii=False, indent=2).encode("utf-8")

    preview_items: list[tuple[str, bytes]] = []
    seen_previews: set[str] = set()
    for idx, preview in enumerate(preview_paths):
        if len(preview_items) >= _MAX_PREVIEWS:
            break
        if preview.is_symlink() or not preview.is_file():
            continue
        member_name = (
            preview.name if _PREVIEW_NAME_RE.fullmatch(preview.name) else f"preview_p{idx + 1}.png"
        )
        if member_name in seen_previews:
            continue
        seen_previews.add(member_name)
        preview_items.append((member_name, _read_checked_file(preview, member_name)))

    prompt_bytes = _build_calibration_prompt(
        base_prompt_text=base_prompt_text,
        preview_names=[name for name, _ in preview_items],
        fallback_name=fallback_name,
    ).encode("utf-8")
    schema_bytes = json.dumps(_profile_json_schema(), ensure_ascii=False).encode("utf-8")

    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as archive:
        _add_bytes_to_tar(archive, "volume_probe.json", probe_bytes)
        _add_bytes_to_tar(archive, "volume_profile.draft.json", draft_bytes)
        _add_bytes_to_tar(archive, "regions_context.json", regions_bytes)
        for member_name, data in preview_items:
            _add_bytes_to_tar(archive, member_name, data)
        _add_bytes_to_tar(archive, "prompt.txt", prompt_bytes)
        _add_bytes_to_tar(archive, "schema.json", schema_bytes)
    return buf.getvalue()


def _fallback_name_from_draft(draft_path: Path) -> str:
    try:
        parsed = json.loads(draft_path.read_text(encoding="utf-8"))
        if isinstance(parsed, dict):
            raw_name = parsed.get("name")
            if isinstance(raw_name, str):
                cleaned = raw_name.replace("\x00", "").strip()
                if cleaned:
                    return cleaned
    except (OSError, ValueError):
        pass
    return "volume_profile"


async def run_monolith_ai_calibrate(
    probe_path: Path,
    draft_path: Path,
    prompt_path: Path,
    preview_paths: Sequence[Path],
    region_context: Mapping[str, object],
    *,
    project_id: uuid.UUID,
    settings: Settings,
) -> dict[str, Any] | None:
    """Вызвать ИИ-калибровщик `volume_profile.v1` на `kg_claude` через SSH.

    При отсутствии настроенного ИИ-окружения, сбое SSH, таймауте или невалидном ответе
    возвращает `None` (безопасный откат на детерминированный `volume_profile.draft.json`).
    """
    pilot = monolith_ai_review.resolve_monolith_ai_pilot(project_id, settings)
    if pilot is None:
        return None
    ssh_config, model = pilot
    if not _MODEL_NAME_RE.fullmatch(model):
        log.warning("cad_monolith_ai_calibrate_invalid_model", model=model)
        return None

    fallback_name = _fallback_name_from_draft(draft_path)
    try:
        tar_bytes = build_calibrate_tar(
            probe_path,
            draft_path,
            prompt_path,
            preview_paths,
            {**region_context, "project_id": str(project_id)},
            fallback_name=fallback_name,
        )
    except (OSError, ValueError) as error:
        log.warning("cad_monolith_ai_calibrate_pack_failed", error=str(error))
        return None

    timeout = int(settings.cad_ai_timeout_seconds)
    remote_cmd = (
        f"python3 -c {shlex.quote(_REMOTE_CALIBRATE_SCRIPT)} {timeout} {shlex.quote(model)}"
    )
    argv = [
        "ssh",
        "-F",
        ssh_config,
        "-o",
        "BatchMode=yes",
        "-o",
        "StrictHostKeyChecking=yes",
        "-o",
        "ConnectTimeout=10",
        _SSH_HOST,
        remote_cmd,
    ]

    try:
        process = await asyncio.create_subprocess_exec(
            *argv,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except OSError as error:
        log.warning("cad_monolith_ai_calibrate_ssh_spawn_failed", error=str(error))
        return None

    try:
        stdout, stderr = await asyncio.wait_for(
            process.communicate(tar_bytes),
            timeout=float(timeout + 60),
        )
    except asyncio.CancelledError:
        with contextlib.suppress(ProcessLookupError):
            process.kill()
        with contextlib.suppress(Exception):
            await process.wait()
        raise
    except TimeoutError:
        with contextlib.suppress(ProcessLookupError):
            process.kill()
        with contextlib.suppress(Exception):
            await process.wait()
        log.warning("cad_monolith_ai_calibrate_timeout", timeout_s=timeout)
        return None

    code = process.returncode if process.returncode is not None else 1
    if code != 0:
        log.warning(
            "cad_monolith_ai_calibrate_failed",
            exit_code=code,
            stderr_tail=stderr.decode("utf-8", errors="replace")[-300:],
        )
        return None

    if len(stdout) > _MAX_RESPONSE_BYTES:
        log.warning("cad_monolith_ai_calibrate_response_too_large", size=len(stdout))
        return None

    try:
        payload = json.loads(stdout)
        validated = validate_volume_profile_candidate(payload, fallback_name=fallback_name)
    except (ValueError, TypeError) as error:
        log.warning("cad_monolith_ai_calibrate_invalid_response", error=str(error))
        return None

    validated["source"] = "ai_calibrated"
    return validated
