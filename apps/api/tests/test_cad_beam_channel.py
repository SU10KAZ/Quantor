"""Доступ к CAD-исполнителю только через локальный сокет. БД не нужна."""

from __future__ import annotations

import asyncio
import hashlib
import tempfile
from pathlib import Path

import pytest

from app.cad_worker import beam_channel
from app.services import cad_beam_model


@pytest.mark.asyncio
async def test_cad_channel_validates_pdf_and_keys_cache_by_input(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    pdf = tmp_path / "case.pdf"
    pdf.write_bytes(b"test")
    sha = hashlib.sha256(b"test").hexdigest()
    calls = []

    async def compute(tmp: Path, payload: bytes) -> bytes:
        assert await asyncio.to_thread((tmp / "source.pdf").read_bytes) == b"test"
        calls.append(payload)
        return b'{"schema":"cad_beams.output.v1","version":"cad_beams.v1","floors":[]}'

    monkeypatch.setattr(beam_channel, "_calculate", compute)
    with tempfile.TemporaryDirectory() as work:
        monkeypatch.setenv("CAD_BEAMS_SOCKET", str(Path(work) / "test.sock"))
        async with beam_channel.listen():
            for payload in [b"one", b"one", b"two"]:
                result = await asyncio.to_thread(cad_beam_model._generate, payload, pdf, sha)
                assert not result.floors
            with pytest.raises(ValueError, match="PDF"):
                await asyncio.to_thread(cad_beam_model._generate, b"one", pdf, "a" * 64)
    assert calls == [b"one", b"two"]
