"""Обмен с TENDER: листы-источники версии расчёта

Revision ID: 0067_tender_calc_sources
Revises: 0066_cad_remark_threads
Create Date: 2026-12-26

ADR-0086: столбец `tender_calc_versions.sources` — свод листов из `sources.json` пакета; сами
файлы листов лежат в объектном хранилище. У прежних версий список пуст.

Откат удаляет столбец; файлы листов в хранилище остаются.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

revision: str = "0067_tender_calc_sources"
down_revision: str | None = "0066_cad_remark_threads"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "tender_calc_versions",
        sa.Column("sources", pg.JSONB(), server_default="[]", nullable=False),
    )
    op.create_check_constraint(
        op.f("ck_tender_calc_versions_sources_is_array"),
        "tender_calc_versions",
        "jsonb_typeof(sources) = 'array'",
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("ck_tender_calc_versions_sources_is_array"), "tender_calc_versions", type_="check"
    )
    op.drop_column("tender_calc_versions", "sources")
