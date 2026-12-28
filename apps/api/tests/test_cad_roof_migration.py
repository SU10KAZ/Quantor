"""Миграции кровли 0065 и 0067: откат убирает таблицы и колонки, подъём возвращает их."""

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


async def _added(engine: AsyncEngine) -> list[str]:
    """Толщина по участку, вид участка и их проверки."""
    async with engine.connect() as connection:
        names = await connection.scalars(
            text(
                "select concat_ws(' ', column_name, is_nullable, column_default)"
                " from information_schema.columns where table_name = 'cad_roof_decisions'"
                " and column_name in ('low_thickness_mm', 'area_kind')"
                " union all select conname::text from pg_constraint"
                " where conname like 'ck_cad_roof_decisions_low_thickness%'"
                " or conname like 'ck_cad_roof_decisions_area_kind%'"
            )
        )
        return sorted(names)


async def test_downgrade_and_upgrade_of_the_decision_columns(migrated_engine: AsyncEngine) -> None:
    # Прежние строки получают вид `roof` умолчанием колонки, толщина у них пустая.
    added = [
        "area_kind NO 'roof'::character varying",
        "ck_cad_roof_decisions_area_kind_known",
        "ck_cad_roof_decisions_low_thickness_accepted",
        "ck_cad_roof_decisions_low_thickness_range",
        "low_thickness_mm YES",
    ]
    assert await _added(migrated_engine) == added

    await _alembic("downgrade", "0066_cad_remark_threads")
    assert await _added(migrated_engine) == []
    assert "cad_roof_decisions" in await _tables(migrated_engine)

    await _alembic("upgrade", "0067_cad_roof_low_thickness")
    assert await _added(migrated_engine) == added
