"""Необязательные поля профиля в пине движка. Только синтетические архивы."""

import hashlib
import json
import zipfile
from pathlib import Path

import pin_engine
import pytest

_DIR = "АР/90_Пайплайн"
_PROFILES = f"{_DIR}/material_profiles.py"
# Исполнение исходника уронило бы тест: движок разбирается только как текст.
_HEAD = "import pymupdf\nimport hatch_pattern\nimport masonry_speckle\nraise SystemExit(9)\n"
_NEW = (
    _HEAD + "GRAY=('a',)\n"
    "OPTIONAL_FIELDS=('masonry_face_min_pen_pt',masonry_speckle.FIELD,hatch_pattern.FIELD)\n"
    "OPTIONAL_FIELDS+=('concrete_hatch_pattern_marks',)\n"
    "def check(body):\n    return set(body)-set(OPTIONAL_FIELDS)\n"
)
_MODULES = {
    f"{_DIR}/hatch_pattern.py": "FIELD='masonry_hatch_samples'\n",
    f"{_DIR}/masonry_speckle.py": "FIELD: str = 'masonry_speckle_signatures'\n",
    f"{_DIR}/tests/test_material_profiles.py": "OPTIONAL_FIELDS=('from_tests',)\n",
}
_FOUR = [
    "concrete_hatch_pattern_marks",
    "masonry_face_min_pen_pt",
    "masonry_hatch_samples",
    "masonry_speckle_signatures",
]


def _archive(path: Path, files: dict[str, str]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(path, "w") as bundle:
        for name, text in files.items():
            bundle.writestr(name, text)
    return path


def _fields(tmp_path: Path, source: str, modules: dict[str, str] | None = None) -> list[str]:
    files = {_PROFILES: source, **(_MODULES if modules is None else modules)}
    return pin_engine.style_profile_optional_fields(_archive(tmp_path / "engine.zip", files))


def test_fields_of_new_and_old_engine(tmp_path: Path) -> None:
    assert _fields(tmp_path, _NEW) == _FOUR
    assert _fields(tmp_path, _HEAD + "OPERATOR_FIELDS=('a',)\n") == []
    assert _fields(tmp_path, "OPTIONAL_FIELDS=()\n") == []


@pytest.mark.parametrize(
    "source",
    [
        "OPTIONAL_FIELDS=tuple(NAMES)\n",
        "OPTIONAL_FIELDS=['a']\n",
        "OPTIONAL_FIELDS='abc'\n",
        "OPTIONAL_FIELDS=masonry_speckle.FIELD\n",
        "OPTIONAL_FIELDS=('a',1)\n",
        "OPTIONAL_FIELDS=('a',NAME)\n",
        "OPTIONAL_FIELDS=('a',*NAMES)\n",
        "OPTIONAL_FIELDS=('a',)+NAMES\n",
        "OPTIONAL_FIELDS=('a',)\nOPTIONAL_FIELDS+=NAMES\n",
        "OPTIONAL_FIELDS=('a',)\nif NEW:\n    OPTIONAL_FIELDS+=('b',)\n",
        "OPTIONAL_FIELDS,OTHER=('a',),1\n",
        "OPTIONAL_FIELDS+=('a',)\n",
        "from shared import OPTIONAL_FIELDS\n",
        "from shared import *\nprint(OPTIONAL_FIELDS)\n",
        "OPTIONAL_FIELDS=('a',missing.FIELD)\n",
        "OPTIONAL_FIELDS=('a',masonry_speckle.OTHER)\n",
        "OPTIONAL_FIELDS=('a'\n",
    ],
)
def test_unreadable_fields_are_an_error(tmp_path: Path, source: str) -> None:
    with pytest.raises(pin_engine.PinError, match="архив движка"):
        _fields(tmp_path, source)


@pytest.mark.parametrize("constant", ["FIELD=1\n", "FIELD='a'\nFIELD+='b'\n", "FIELD=NAME\n"])
def test_module_constant_must_be_a_string(tmp_path: Path, constant: str) -> None:
    modules = {**_MODULES, f"{_DIR}/masonry_speckle.py": constant}
    with pytest.raises(pin_engine.PinError, match="FIELD - не строковая константа"):
        _fields(tmp_path, _NEW, modules)


def test_profile_module_must_be_single(tmp_path: Path) -> None:
    with pytest.raises(pin_engine.PinError, match="найдено 0"):
        pin_engine.style_profile_optional_fields(_archive(tmp_path / "none.zip", _MODULES))
    with pytest.raises(pin_engine.PinError, match="найдено 2"):
        _fields(tmp_path, _NEW, {**_MODULES, "old/material_profiles.py": _NEW})


def test_check_archive_compares_only_the_list(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Шаг сборки образов: нужен один архив, без checkout; pins.json не меняется."""
    pins = tmp_path / "pins.json"
    monkeypatch.setattr(pin_engine, "PINS_PATH", pins)
    new = str(_archive(tmp_path / "new.zip", {_PROFILES: _NEW, **_MODULES}))
    old = str(_archive(tmp_path / "old.zip", {_PROFILES: _HEAD}))

    def check(engine: dict[str, object], archive: str) -> int:
        text = json.dumps({"engine": engine})
        pins.write_text(text, "utf-8")
        code = pin_engine.main(["--check-archive", archive])
        assert pins.read_text("utf-8") == text
        return code

    key = "style_profile_optional_fields"
    assert check({key: _FOUR}, new) == 0
    # Старый пин без ключа портал читает как пустой список.
    assert check({key: []}, old) == check({}, old) == 0
    capsys.readouterr()

    for engine, archive in (({key: []}, new), ({}, new), ({key: _FOUR}, old), ({key: "a"}, old)):
        assert check(engine, archive) == 1
        assert f"engine.{key} в pins.json не совпал с архивом" in capsys.readouterr().err
    assert check({key: []}, str(tmp_path / "missing.zip")) == 1
    assert "не прочитан архив движка" in capsys.readouterr().err


@pytest.mark.parametrize("argv", [[], ["--engine", "a", "--check-archive", "b"]])
def test_checkout_or_archive_is_required_but_not_both(argv: list[str]) -> None:
    with pytest.raises(SystemExit) as caught:
        pin_engine.main(argv)
    assert caught.value.code == 2


def test_check_reports_and_write_updates_the_list(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    """Список идёт из проверенного архива; `--check` показывает расхождение и ничего не пишет."""
    files = {_PROFILES: _NEW, **_MODULES}
    manifest = json.dumps(
        {
            "version": "demo",
            "source_snapshot_sha256": "0" * 64,
            "files": [
                {"file": name, "sha256": hashlib.sha256(text.encode()).hexdigest()}
                for name, text in files.items()
            ],
        }
    )
    archive = _archive(tmp_path / "engine" / "demo.zip", {**files, "MANIFEST.json": manifest})
    engine = {
        "version": "demo",
        "repo_ref": "a" * 40,
        "archive_path": "engine/demo.zip",
        "archive_sha256": hashlib.sha256(archive.read_bytes()).hexdigest(),
        "manifest_sha256": hashlib.sha256(manifest.encode()).hexdigest(),
        "source_snapshot_sha256": "0" * 64,
        "archive_entries": len(files) + 1,
        "max_unpacked_bytes": 1 << 20,
        "style_profile_optional_fields": [],
    }
    pins = tmp_path / "pins.json"
    before = json.dumps({"engine": engine, "generators": {}})
    pins.write_text(before, "utf-8")
    monkeypatch.setattr(pin_engine, "PINS_PATH", pins)
    monkeypatch.setattr(pin_engine, "head_commit", lambda _engine: "a" * 40)
    monkeypatch.setattr(pin_engine, "generators_section", lambda _engine, current: current)

    assert pin_engine.main(["--engine", str(tmp_path), "--check"]) == 1
    assert f"engine.style_profile_optional_fields: [] -> {_FOUR}" in capsys.readouterr().out
    assert pins.read_text("utf-8") == before

    assert pin_engine.main(["--engine", str(tmp_path)]) == 0
    engine["style_profile_optional_fields"] = _FOUR
    assert json.loads(pins.read_bytes()) == {"engine": engine, "generators": {}}
    assert pin_engine.main(["--engine", str(tmp_path), "--check"]) == 0
