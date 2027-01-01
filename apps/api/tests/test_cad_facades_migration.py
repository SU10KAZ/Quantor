"""Миграции видов фасада (0040) и оболочки (0073)."""

from __future__ import annotations

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine

from tests.test_schema_matches_migrations import _alembic, migrated_engine

__all__ = ["migrated_engine"]


async def _exists(engine: AsyncEngine) -> bool:
    async with engine.connect() as connection:
        found = await connection.scalar(
            text(
                "select count(*) from information_schema.tables"
                " where table_schema = 'public' and table_name = 'cad_facade_views'"
            )
        )
        return bool(found == 1)


async def test_downgrade_and_upgrade_of_the_facade_views_migration(
    migrated_engine: AsyncEngine,
) -> None:
    assert await _exists(migrated_engine)

    await _alembic("downgrade", "0039_section_levels_auto_accept")
    assert not await _exists(migrated_engine)

    await _alembic("upgrade", "0040_cad_facade_views")
    assert await _exists(migrated_engine)


async def _v2_schema(engine: AsyncEngine) -> set[str]:
    async with engine.connect() as connection:
        names = await connection.scalars(
            text(
                "select table_name from information_schema.tables where table_schema = 'public'"
                " and table_name in ('cad_facade_legend_items', 'cad_facade_bindings')"
                " union all select column_name from information_schema.columns"
                " where table_schema = 'public' and table_name = 'cad_facade_views'"
                " and column_name in ('elements_v2', 'issues_v2')"
                " and data_type = 'jsonb' and is_nullable = 'YES'"
            )
        )
        return set(names)


async def test_facades_v2_upgrade_downgrade_and_checks(migrated_engine: AsyncEngine) -> None:
    added = {"cad_facade_legend_items", "cad_facade_bindings", "elements_v2", "issues_v2"}
    assert await _v2_schema(migrated_engine) == added
    await _alembic("downgrade", "0072_cad_vor_group_key_128")
    assert await _exists(migrated_engine)
    assert await _v2_schema(migrated_engine) == set()
    await _alembic("upgrade", "0073_cad_facades_v2")
    assert await _v2_schema(migrated_engine) == added

    # Временные копии наследуют CHECK, без внешних ключей на проекты и задания.
    async with migrated_engine.begin() as connection:
        await connection.execute(
            text(
                "create temporary table legend_checks "
                "(like cad_facade_legend_items including constraints including defaults)"
                " on commit drop"
            )
        )
        await connection.execute(
            text(
                "create temporary table binding_checks "
                "(like cad_facade_bindings including constraints including defaults)"
                " on commit drop"
            )
        )
        legend = text(
            "insert into legend_checks (id, workspace_id, project_id, job_id, revision_id,"
            " legend_key, label, system, material_label, source_kind, status, finish_thickness_mm,"
            " reveal_depth_mm) values (gen_random_uuid(), gen_random_uuid(), gen_random_uuid(),"
            " gen_random_uuid(), gen_random_uuid(), 'k', 'A', :system, 'A', :source, :status,"
            " :thickness, :depth)"
        )
        valid: dict[str, object] = {
            "system": "nvf",
            "source": "observed",
            "status": "candidate",
            "thickness": None,
            "depth": None,
        }
        await connection.execute(legend, valid)
        for patch in (
            {"system": "other"},
            {"source": "guessed"},
            {"status": "pending"},
            {"thickness": 0},
            {"depth": -1},
        ):
            with pytest.raises(IntegrityError) as error:
                async with connection.begin_nested():
                    await connection.execute(legend, {**valid, **patch})
            assert getattr(error.value.orig, "sqlstate", None) == "23514"

        binding = text(
            "insert into binding_checks (id, workspace_id, project_id, facade_view_id,"
            " binding_status) values (gen_random_uuid(), gen_random_uuid(), gen_random_uuid(),"
            " gen_random_uuid(), :status)"
        )
        await connection.execute(binding, {"status": "manual"})
        with pytest.raises(IntegrityError) as error:
            async with connection.begin_nested():
                await connection.execute(binding, {"status": "guessed"})
        assert getattr(error.value.orig, "sqlstate", None) == "23514"
