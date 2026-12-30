"""Локальный канал построения балок для API и экспорта. Без TCP и общих файлов проекта."""

from __future__ import annotations

import asyncio
import hashlib
import os
import tempfile
from collections import OrderedDict
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from pathlib import Path

import structlog

from app.services.cad_beam_model import HEADER, LIMIT, _Output

_log = structlog.get_logger(__name__)


async def _calculate(tmp: Path, payload: bytes) -> bytes:
    runner = Path(os.environ["CAD_GENERATORS_ROOT"]) / "cad_beams" / "run.py"
    await asyncio.to_thread((tmp / "in.json").write_bytes, payload)
    proc = await asyncio.create_subprocess_exec(
        os.environ["CAD_MODEL_PYTHON"],
        "-I",
        "-B",
        str(runner),
        "in.json",
        "source.pdf",
        "out.json",
        cwd=tmp,
        stdin=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.DEVNULL,
        env={"OPENBLAS_NUM_THREADS": "1"},
    )
    try:
        if await proc.wait() != 0:
            raise ValueError("Ошибка расчёта")
    finally:
        if proc.returncode is None:
            with suppress(ProcessLookupError):
                proc.kill()
            await proc.wait()
    raw = await asyncio.to_thread((tmp / "out.json").read_bytes)
    if len(raw) > LIMIT:
        raise ValueError("Слишком большой результат")
    _Output.model_validate_json(raw)
    return raw


async def _receive(reader: asyncio.StreamReader, path: Path, size: int, sha: bytes) -> None:
    h = hashlib.sha256()
    with path.open("xb") as target:
        while size:
            part = await reader.readexactly(min(1024 * 1024, size))
            await asyncio.to_thread(target.write, part)
            h.update(part)
            size -= len(part)
    if h.hexdigest().encode() != sha:
        raise ValueError("PDF изменился")


@asynccontextmanager
async def listen() -> AsyncIterator[None]:
    path = os.getenv("CAD_BEAMS_SOCKET")
    if not path:
        yield
        return
    gate = asyncio.Lock()
    # В пределах одного процесса и версии движка. В ключе весь вход, включая
    # посадку на сетку, уровни, редакцию масок и SHA оригинального файла.
    cache: OrderedDict[tuple[bytes, bytes], bytes] = OrderedDict()

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            async with asyncio.timeout(100), gate:
                sha, size, length = HEADER.unpack(await reader.readexactly(HEADER.size))
                if not 0 < size <= LIMIT or not 0 < length <= 1024**3:
                    raise ValueError("Превышен размер файла")
                payload = await reader.readexactly(size)
                key = sha, hashlib.sha256(payload).digest()
                if key in cache:
                    cache.move_to_end(key)
                    writer.write(b"C" + cache[key])
                else:
                    writer.write(b"P")
                    await writer.drain()
                    with tempfile.TemporaryDirectory() as work:
                        tmp = Path(work)
                        await _receive(reader, tmp / "source.pdf", length, sha)
                        raw = await _calculate(tmp, payload)
                    if len(raw) < 8_000_000:
                        cache[key] = raw
                        if len(cache) > 4:
                            cache.popitem(last=False)
                    writer.write(raw)
                await writer.drain()
        except (ValueError, OSError, asyncio.IncompleteReadError) as exc:
            _log.warning("cad_beams_failed", kind=type(exc).__name__)
        finally:
            writer.close()

    async with await asyncio.start_unix_server(handle, path=path, backlog=12):
        yield
