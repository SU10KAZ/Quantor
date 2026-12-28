"""Миграция подземной гидроизоляции 0069: откат убирает обе таблицы, подъём - возвращает пустыми."""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.test_schema_matches_migrations import _alembic, migrated_engine

__all__ = ["migrated_engine"]

TABLES = {"cad_underground_parts", "cad_underground_settings"}


async def _tables(engine: AsyncEngine) -> set[str]:
    async with engine.connect() as connection:
        names = await connection.scalars(
            text(
                "select table_name from information_schema.tables where table_schema = 'public'"
                " and table_name like 'cad_underground%'"
            )
        )
        return set(names)


async def test_downgrade_and_upgrade(migrated_engine: AsyncEngine) -> None:
    assert await _tables(migrated_engine) == TABLES

    await _alembic("downgrade", "0068_cad_waterproofing")
    assert await _tables(migrated_engine) == set()

    await _alembic("upgrade", "0069_cad_underground")
    assert await _tables(migrated_engine) == TABLES
    async with migrated_engine.connect() as connection:
        # Отметок и заведения миграция не вносит: их вводит человек.
        for query in (
            "select count(*) from cad_underground_parts",
            "select count(*) from cad_underground_settings",
        ):
            assert await connection.scalar(text(query)) == 0
