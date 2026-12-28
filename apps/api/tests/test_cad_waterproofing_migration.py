"""Миграция гидроизоляции 0068: откат убирает обе таблицы, подъём возвращает их пустыми."""

from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.test_schema_matches_migrations import _alembic, migrated_engine

__all__ = ["migrated_engine"]

TABLES = {"cad_waterproofing_templates", "cad_wet_room_decisions"}


async def _tables(engine: AsyncEngine) -> set[str]:
    async with engine.connect() as connection:
        names = await connection.scalars(
            text(
                "select table_name from information_schema.tables where table_schema = 'public'"
                " and table_name in ('cad_waterproofing_templates', 'cad_wet_room_decisions')"
            )
        )
        return set(names)


async def test_downgrade_and_upgrade(migrated_engine: AsyncEngine) -> None:
    assert await _tables(migrated_engine) == TABLES

    await _alembic("downgrade", "0067_cad_roof_low_thickness")
    assert await _tables(migrated_engine) == set()

    await _alembic("upgrade", "0068_cad_waterproofing")
    assert await _tables(migrated_engine) == TABLES
    async with migrated_engine.connect() as connection:
        # Значений состава миграция не вносит: их вводит человек.
        assert (
            await connection.scalar(text("select count(*) from cad_waterproofing_templates")) == 0
        )
