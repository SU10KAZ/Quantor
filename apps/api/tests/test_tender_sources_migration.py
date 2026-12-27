"""Миграция 0067 (листы-источники): откат убирает столбец, подъём возвращает его."""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.test_schema_matches_migrations import _alembic, migrated_engine

__all__ = ["migrated_engine"]


async def _has_column(engine: AsyncEngine) -> bool:
    async with engine.connect() as connection:
        count = await connection.scalar(
            text(
                "select count(*) from information_schema.columns"
                " where table_schema = 'public' and table_name = 'tender_calc_versions'"
                " and column_name = 'sources'"
            )
        )
        return bool(count)


async def test_downgrade_and_upgrade_of_the_sources_migration(
    migrated_engine: AsyncEngine,
) -> None:
    assert await _has_column(migrated_engine)

    await _alembic("downgrade", "0066_cad_remark_threads")
    assert not await _has_column(migrated_engine)

    await _alembic("upgrade", "0067_tender_calc_sources")
    assert await _has_column(migrated_engine)
