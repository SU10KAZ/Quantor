"""Разбор тома КР по листу: модель всего тома в памяти не держится."""

from __future__ import annotations

import json

import pytest

from app.services.monolith_kr_views import each_page
from tests.monolith_source_fixtures import kr_page, pages_file


@pytest.mark.parametrize("indent", [None, 2])
@pytest.mark.parametrize("ascii_only", [True, False])
def test_volume_is_parsed_page_by_page(indent: int | None, ascii_only: bool) -> None:
    """Скобки и кавычки в подписях, ключ «pages» внутри листа и после него разбор не путают."""
    pages = [
        kr_page(1, title='План {5} "этажа" \\'),
        kr_page(2, title='"pages": [{'),
        kr_page(3),
    ]
    pages[1]["diagnostics"]["pages"] = [{"a": {}}]
    raw = json.dumps(
        {"meta": {"pages": [{"page": 9}]}, "note": "pages", "pages": pages, "tail": {"x": [{}]}},
        ensure_ascii=ascii_only,
        indent=indent,
    ).encode()
    assert list(each_page(raw)) == pages_file(*pages).pages


@pytest.mark.parametrize("raw", [b"{}", b'{"pages": []}', b"[]", b""])
def test_volume_without_pages(raw: bytes) -> None:
    assert list(each_page(raw)) == []
