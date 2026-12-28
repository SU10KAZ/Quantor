"""Временный pins.json для тестов CAD: версии и sha256 параметров заглушек генераторов."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any, Final

from app.services import cad as cad_service

REPO_PINS: Final = Path(__file__).resolve().parents[3] / "tools" / "cad_engine" / "pins.json"
# Старый пин: ключа `style_profile_optional_fields` в разделе engine нет.
NO_KEY: Final = object()


def _entry(params: Path, version: str) -> dict[str, Any]:
    raw = params.read_bytes()
    return {
        "generator_version": version,
        "params_path": f"generators/{params.parent.parent.name}/params/{params.name}",
        "params_sha256": hashlib.sha256(raw).hexdigest(),
        "params_canonical_sha256": cad_service.params_sha256(json.loads(raw)),
    }


def write_pins(
    directory: Path,
    *,
    mep: Path | None = None,
    walls: Path | None = None,
    mep_version: str = "cad_mep.v1",
    walls_version: str = "cad_walls.v1",
    floor3d_version: str = "cad_floor3d_dxf.v2",
    mep_cad_checks: object = None,
) -> str:
    """Пишет `directory/pins.json` с генераторами по файлам параметров; возвращает путь строкой.

    `mep` и `walls` - файлы `params/v1.json` заглушек; не заданный генератор в pins не попадает.
    `mep_cad_checks` - значение `supports_cad_checks`; None - ключа нет, как у старого пина.
    """
    generators: dict[str, Any] = {"path": "generators"}
    if mep is not None:
        generators["cad_mep"] = _entry(mep, mep_version)
        if mep_cad_checks is not None:
            generators["cad_mep"]["supports_cad_checks"] = mep_cad_checks
    if walls is not None:
        generators["cad_walls"] = _entry(walls, walls_version) | {
            "floor3d_dxf_version": floor3d_version
        }
    target = directory / "pins.json"
    target.write_text(
        json.dumps({"schema": "quantor.cad_engine.pins.v1", "generators": generators}),
        encoding="utf-8",
    )
    return str(target)


def write_style_pins(directory: Path, optional_fields: object) -> str:
    """Копия pins.json репозитория со своим списком необязательных полей профиля; путь строкой.

    Повторный вызов с тем же каталогом - смена или откат пина на ходу.
    """
    pins = json.loads(REPO_PINS.read_text(encoding="utf-8"))
    pins["engine"].pop("style_profile_optional_fields", None)
    if optional_fields is not NO_KEY:
        pins["engine"]["style_profile_optional_fields"] = optional_fields
    target = directory / "pins.json"
    target.write_text(json.dumps(pins, ensure_ascii=False), encoding="utf-8")
    return str(target)
