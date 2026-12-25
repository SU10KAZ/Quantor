"""Миграция 0066 (переписка по замечаниям): откат убирает таблицы, подъём возвращает их."""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.test_schema_matches_migrations import _alembic, migrated_engine

__all__ = ["migrated_engine"]


async def _tables(engine: AsyncEngine) -> set[str]:
    async with engine.connect() as connection:
        names = await connection.scalars(
            text(
                "select table_name from information_schema.tables"
                " where table_schema = 'public'"
                " and table_name in ('cad_remark_threads', 'cad_remark_events')"
            )
        )
        return set(names)


async def test_downgrade_and_upgrade_of_the_remark_threads_migration(
    migrated_engine: AsyncEngine,
) -> None:
    both = {"cad_remark_threads", "cad_remark_events"}
    assert await _tables(migrated_engine) == both

    await _alembic("downgrade", "0065_cad_roof")
    assert await _tables(migrated_engine) == set()

    await _alembic("upgrade", "0066_cad_remark_threads")
    assert await _tables(migrated_engine) == both
