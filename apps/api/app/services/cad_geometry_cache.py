"""Локальный кеш четырёх процессов API. Содержимое можно потерять в любой момент.

Версия образа разделяет алгоритмы. Снимки неизменяемы, новую версию входов
читают по новому адресу. Файловые блокировки не переживают падение процесса.
"""

from __future__ import annotations

import asyncio
import fcntl
import hashlib
import os
import sqlite3
import threading
import time
import zlib
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager, suppress
from pathlib import Path
from typing import Final

from app.core.logging import get_logger

log = get_logger(__name__)
MAX_BYTES: Final = 384 * 1024**2
MAX_ITEM: Final = 32 * 1024**2
MAX_ROWS: Final = 4096
MAX_AGE: Final = 86400
_ERRORS = (OSError, sqlite3.Error, zlib.error)


def enabled() -> bool:
    return bool(
        os.getenv("QUANTOR_GEOMETRY_CACHE_DIR") and os.getenv("QUANTOR_GEOMETRY_CACHE_VERSION")
    )


def fingerprint(value: object) -> str:
    return hashlib.sha256(repr(value).encode()).hexdigest()


def _address(namespace: str, key: str) -> str:
    return fingerprint(("v1", os.getenv("QUANTOR_GEOMETRY_CACHE_VERSION"), namespace, key))


def _root() -> Path:
    root = Path(os.environ["QUANTOR_GEOMETRY_CACHE_DIR"])
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    if root.is_symlink() or root.stat().st_uid != os.geteuid() or root.stat().st_mode & 0o077:
        raise PermissionError("Cache directory must be private")
    return root


# Одно соединение на процесс. Сжатие и проверка данных идут вне секции.
# Открытие и закрытие последнего соединения иначе сбрасывает WAL на каждом листе.
_mutex = threading.Lock()
_connection: tuple[int, Path, sqlite3.Connection] | None = None


@contextmanager
def _connect() -> Iterator[sqlite3.Connection]:
    global _connection
    path = _root() / "geometry.sqlite"
    pid = os.getpid()
    with _mutex:
        if _connection and (_connection[:2] != (pid, path) or not path.exists()):
            _connection[2].close()
            _connection = None
        try:
            if _connection is None:
                db = sqlite3.connect(path, timeout=0.25, check_same_thread=False)
                _connection = (pid, path, db)
                db.execute("PRAGMA journal_mode=WAL")
                db.execute("PRAGMA synchronous=NORMAL")
                db.execute(
                    "CREATE TABLE IF NOT EXISTS entries(id TEXT PRIMARY KEY, ts INTEGER, data BLOB)"
                )
            with _connection[2] as db:
                yield db
        except sqlite3.Error:
            if _connection:
                _connection[2].close()
                _connection = None
            raise


def _read(address: str) -> bytes | None:
    try:
        with _connect() as db:
            row = db.execute(
                "SELECT data FROM entries WHERE id=? AND ts>=?",
                (address, int(time.time()) - MAX_AGE),
            ).fetchone()
        if row and isinstance(row[0], bytes):
            packed = row[0]
            decoder = zlib.decompressobj()
            raw = decoder.decompress(packed[32:], MAX_ITEM + 1)
            if (
                decoder.eof
                and len(raw) <= MAX_ITEM
                and hashlib.sha256(address.encode() + raw).digest() == packed[:32]
            ):
                return raw
    except _ERRORS as exc:
        log.warning("geometry_cache_read_failed", error=type(exc).__name__)
    return None


def _write(address: str, data: bytes) -> None:
    try:
        packed = hashlib.sha256(address.encode() + data).digest() + zlib.compress(data, 1)
        with _connect() as db:
            now = int(time.time())
            db.execute("INSERT OR REPLACE INTO entries VALUES (?,?,?)", (address, now, packed))
            db.execute("DELETE FROM entries WHERE ts<?", (now - MAX_AGE,))
            total, count = db.execute("SELECT sum(length(data)),count(*) FROM entries").fetchone()
            if total > MAX_BYTES or count > MAX_ROWS:
                for ident, size in db.execute(
                    "SELECT id,length(data) FROM entries ORDER BY rowid"
                ).fetchall():
                    db.execute("DELETE FROM entries WHERE id=?", (ident,))
                    total -= size
                    count -= 1
                    if total <= MAX_BYTES and count <= MAX_ROWS:
                        break
    except _ERRORS as exc:
        log.warning("geometry_cache_write_failed", error=type(exc).__name__)


async def read(namespace: str, key: str) -> bytes | None:
    if not enabled():
        return None
    return await asyncio.to_thread(_read, _address(namespace, key))


async def write(namespace: str, key: str, data: bytes) -> None:
    if enabled() and len(data) <= MAX_ITEM:
        await asyncio.to_thread(_write, _address(namespace, key), data)


@asynccontextmanager
async def claim(namespace: str, key: str, wait: float = 0) -> AsyncIterator[bool]:
    """Полосы блокировок ограничивают число файлов. Разные уровни берут разные полосы."""
    fd = None
    acquired = False
    try:
        if enabled():
            try:
                stripe = _address(namespace, key)[:3]
                fd = os.open(_root() / f"{namespace}-{stripe}.lock", os.O_CREAT | os.O_RDWR, 0o600)
                deadline = time.monotonic() + wait
                while True:
                    try:
                        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        acquired = True
                        break
                    except BlockingIOError:
                        if time.monotonic() >= deadline:
                            break
                        await asyncio.sleep(0.025)
            except OSError:
                pass
        yield acquired
    finally:
        if fd is not None:
            with suppress(OSError):
                os.close(fd)


@asynccontextmanager
async def lock(namespace: str, key: str) -> AsyncIterator[None]:
    async with claim(namespace, key, wait=5):
        yield
