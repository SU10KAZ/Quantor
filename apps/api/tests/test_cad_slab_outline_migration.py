"""Миграция 0064 (контур принятой плиты): откат убирает столбец, подъём возвращает."""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.test_schema_matches_migrations import _alembic, migrated_engine

__all__ = ["migrated_engine"]


async def _column_exists(engine: AsyncEngine) -> bool:
    async with engine.connect() as connection:
        found = await connection.scalar(
            text(
                "select count(*) from information_schema.columns"
                " where table_schema = 'public' and table_name = 'cad_construction_props'"
                " and column_name = 'accepted_outline'"
            )
        )
        return bool(found == 1)


async def test_downgrade_and_upgrade_of_the_slab_outline_migration(
    migrated_engine: AsyncEngine,
) -> None:
    assert await _column_exists(migrated_engine)
    await _alembic("downgrade", "0063_cad_review_frames")
    assert not await _column_exists(migrated_engine)
    await _alembic("upgrade", "0064_cad_slab_accepted_outline")
    assert await _column_exists(migrated_engine)
