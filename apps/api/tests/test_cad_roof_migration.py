"""Миграция 0065 (кровля): откат убирает таблицы, подъём возвращает их."""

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
                " and table_name in ('cad_roof_templates', 'cad_roof_decisions')"
            )
        )
        return set(names)


async def test_downgrade_and_upgrade_of_the_roof_migration(migrated_engine: AsyncEngine) -> None:
    both = {"cad_roof_templates", "cad_roof_decisions"}
    assert await _tables(migrated_engine) == both

    await _alembic("downgrade", "0064_cad_slab_accepted_outline")
    assert await _tables(migrated_engine) == set()

    await _alembic("upgrade", "0065_cad_roof")
    assert await _tables(migrated_engine) == both
