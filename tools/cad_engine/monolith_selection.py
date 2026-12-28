"""Чтение текста для штатного sheet_kind при отборе планов КР."""

from __future__ import annotations

import hashlib
import json
import sys
from collections.abc import Callable
from pathlib import Path
from typing import cast

import pymupdf

from cad_monolith import pipeline, version
from cad_monolith.params import Params

Classifier = Callable[[pymupdf.Page, Params], tuple[str | None, str | None]]

# Интерфейс страницы ограничен вызовами этих модулей. При новом пине
# сначала повторить проверку эквивалентности, до неё использовать обычный Page.
_REF = "d546bd1258231d6a071304febd79ad6a0e9ce0a4"
_SOURCES = {
    "axes": "f989bdac29b2acc2141b93bc527d0e77e97b7d640ff2e1abaeff8c9aabb07e23",
    "line_plans": "8231638162e17f7472e06dbb15714928f5af5d305d84ac47742aafa2185eca5e",
    "page_cache": "999a46034e64d7b067bb07a396fa7fcb652b267e6f7f3d04eb0144a5bb66ebdd",
    "pipeline": "877bc22d9d1e2583ee434d50465c63e16d669c85046ff96e9049d33acd2fe393",
}


def _compatible(pins: Path) -> bool:
    try:
        data = json.loads(pins.read_bytes())
        if not (
            data["engine"]["repo_ref"] == _REF
            and data["packages"]["PyMuPDF"] == pymupdf.VersionBind == "1.28.2"
            and data["generators"]["cad_monolith"]["generator_version"]
            == version.GENERATOR_VERSION
            == "cad_monolith.v0.26.1"
            and pymupdf.TEXTFLAGS_DICT & ~pymupdf.TEXT_PRESERVE_IMAGES
            == pymupdf.TEXTFLAGS_TEXT
            == pymupdf.TEXTFLAGS_WORDS
        ):
            return False
        for name, digest in _SOURCES.items():
            module = sys.modules.get(f"cad_monolith.{name}")
            if module is None or not module.__file__:
                return False
            source = Path(module.__file__).read_bytes().replace(b"\r\n", b"\n")
            if hashlib.sha256(source).hexdigest() != digest:
                return False
    except (OSError, ValueError, KeyError, TypeError):
        return False
    return True


class _SheetText:
    """На один вызов: page_cache пишет снимок в адаптер, Page остаётся исходным."""

    def __init__(self, page: pymupdf.Page) -> None:
        self._page = page
        self.number = page.number
        self.xref = page.xref
        self.rotation = page.rotation
        self.cropbox = page.cropbox
        self.mediabox = page.mediabox
        self._contents = page.get_contents()
        self._text = page.get_textpage(flags=pymupdf.TEXTFLAGS_TEXT)

    def get_contents(self) -> list[int]:
        return self._contents

    def get_text(
        self,
        option: str,
        *,
        flags: int | None = None,
        clip: pymupdf.Rect | None = None,
    ) -> object:
        if clip is None and (
            (option == "dict" and flags == pymupdf.TEXTFLAGS_TEXT)
            or (option in ("text", "words") and flags is None)
        ):
            return self._page.get_text(option, textpage=self._text)
        return self._page.get_text(option, flags=flags, clip=clip)


def _classify(page: pymupdf.Page, params: Params) -> tuple[str | None, str | None]:
    # Внешний классификатор аннотирован конкретным Page. Адаптер допустим
    # только на проверенном пути sheet_kind → page_cache, без наследования Page.
    return pipeline.sheet_kind(cast(pymupdf.Page, _SheetText(page)), params)


def selection_classifier() -> Classifier:
    """Проверить совместимость один раз на PDF. Ошибки чтения PDF передать выше."""
    if _compatible(Path(__file__).with_name("pins.json")):
        return _classify
    return pipeline.sheet_kind
