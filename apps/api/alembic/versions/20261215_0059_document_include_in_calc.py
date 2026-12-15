"""Признак участия документа в расчёте: documents.include_in_calc

Revision ID: 0059_document_include_in_calc
Revises: 0058_cad_monolith_sheets
Create Date: 2026-12-15

Добавляет nullable boolean колонку `include_in_calc` в таблицу `documents`:
`NULL` означает автоопределение по разделу, `true`/`false` — ручной выбор инженера.
Откат удаляет колонку `include_in_calc`.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0059_document_include_in_calc"
down_revision: str | None = "0058_cad_monolith_sheets"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("documents", sa.Column("include_in_calc", sa.Boolean(), nullable=True))


def downgrade() -> None:
    op.drop_column("documents", "include_in_calc")
