"""Контракт отбора с исходным классификатором закреплённого CAD-движка."""

import json
from pathlib import Path

import pymupdf
import pytest

import monolith_selection as selection
from cad_monolith.params import load_params
from cad_monolith.pipeline import sheet_kind

_PLAN = "План плиты перекрытия"
_SCHEME = "Схема расположения несущих конструкций"


def _write(page: pymupdf.Page, lines: tuple[str, ...]) -> None:
    writer = pymupdf.TextWriter(page.rect)
    for i, line in enumerate(lines):
        writer.append((40, 50 + 30 * i), line, font=pymupdf.Font("helv"))
    writer.write_text(page)


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
@pytest.mark.parametrize(
    ("lines", "kind"),
    [
        (("Разрез 1-1",), None),
        ((_PLAN,), "horizontal"),
        (("Схема расположения вертикальных элементов",), "vertical"),
        (("План фундаментной плиты",), "foundation"),
        (("Ведомость рабочих чертежей", _PLAN, _PLAN, _PLAN), None),
        ((_SCHEME, "1/А 1/Б 1/В 1/1 1/2 1/3"), "combined"),
        # Название схемы достаточно само по себе; марки нужны плану без него.
        ((_SCHEME, "1/А 1/Б 1/В 1/1 1/2"), "combined"),
        (("План несущих конструкций", "2.А 2.Б 2.В 2.1 2.2 2.3"), None),
        (("Содержание тома", _SCHEME, _SCHEME), None),
        (("План несущих конструкций", "2.А 2.Б 2.В 2.Г 2.1 2.2 2.3 2.4"), "combined"),
    ],
)
def test_original_kind_and_title(
    lines: tuple[str, ...], kind: str | None, rotation: int
) -> None:
    classify = selection.selection_classifier()
    assert classify is not sheet_kind, "При изменении пина повторить проверку адаптера"
    params = load_params(None)
    with pymupdf.open() as doc:
        page = doc.new_page()
        _write(page, lines)
        page.set_cropbox(pymupdf.Rect(10, 10, 570, 760))
        page.set_rotation(rotation)
        expected = sheet_kind(doc[0], params)
        state = vars(page).copy()
        assert expected[0] == kind
        assert classify(page, params) == expected
        assert vars(page) == state


def test_fresh_text_after_edit_and_native_clip() -> None:
    params = load_params(None)
    classify = selection.selection_classifier()
    with pymupdf.open() as doc:
        page = doc.new_page()
        assert classify(page, params) == (None, None)
        _write(page, (_PLAN,))
        assert classify(page, params) == ("horizontal", _PLAN)
        reader = selection._SheetText(page)
        clip = pymupdf.Rect(0, 0, 20, 20)
        for mode in ("text", "words", "dict"):
            assert reader.get_text(mode, clip=clip) == page.get_text(mode, clip=clip)
        assert reader.get_text("dict", flags=0) == page.get_text("dict", flags=0)


def test_missing_invalid_or_changed_pins(tmp_path: Path) -> None:
    original = Path(selection.__file__).with_name("pins.json")
    assert selection._compatible(original)
    path = tmp_path / "pins.json"
    assert not selection._compatible(path)
    for invalid in (b"{", b"null", b"{}", b'{"engine":[]}'):
        path.write_bytes(invalid)
        assert not selection._compatible(path)
    for keys in (
        ("engine", "repo_ref"),
        ("packages", "PyMuPDF"),
        ("generators", "cad_monolith", "generator_version"),
    ):
        data = json.loads(original.read_bytes())
        node = data
        for key in keys[:-1]:
            node = node[key]
        node[keys[-1]] = "unverified"
        path.write_text(json.dumps(data), encoding="utf-8")
        assert not selection._compatible(path)


@pytest.mark.parametrize("module", ["pipeline", "page_cache", "line_plans", "axes"])
def test_changed_source_uses_original_page(
    monkeypatch: pytest.MonkeyPatch, module: str
) -> None:
    monkeypatch.setitem(selection._SOURCES, module, "0" * 64)
    assert selection.selection_classifier() is sheet_kind
