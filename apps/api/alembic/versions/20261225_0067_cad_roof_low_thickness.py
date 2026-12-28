"""Кровля CAD: наименьшая толщина на отдельном участке и вид участка в решении

Revision ID: 0067_cad_roof_low_thickness
Revises: 0066_cad_remark_threads
Create Date: 2026-12-25

ADR-0064, этап Э3, таблица `cad_roof_decisions`:
- `low_thickness_mm` (необязательная) - толщина, которая на этом участке заменяет наименьшую толщину
  слоя по уклону из состава;
- `area_kind` - вид участка на момент решения, `roof` или `ramp`. Рамп среди участков до этого этапа
  не было, поэтому прежние решения получают `roof`.

Откат удаляет обе колонки: введённые толщины теряются, решения по рампам остаются решениями.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0067_cad_roof_low_thickness"
down_revision: str | None = "0066_cad_remark_threads"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = "cad_roof_decisions"
CHECKS = {
    "ck_cad_roof_decisions_low_thickness_range": (
        "low_thickness_mm > 0 and low_thickness_mm <= 1000"
    ),
    "ck_cad_roof_decisions_low_thickness_accepted": (
        "low_thickness_mm is null or decision = 'accepted'"
    ),
    "ck_cad_roof_decisions_area_kind_known": "area_kind in ('roof', 'ramp')",
}


def upgrade() -> None:
    op.add_column(TABLE, sa.Column("low_thickness_mm", sa.Float(), nullable=True))
    op.add_column(
        TABLE,
        sa.Column(
            "area_kind", sa.String(length=16), server_default=sa.text("'roof'"), nullable=False
        ),
    )
    for name, rule in CHECKS.items():
        op.create_check_constraint(op.f(name), TABLE, rule)


def downgrade() -> None:
    for name in CHECKS:
        op.drop_constraint(op.f(name), TABLE, type_="check")
    op.drop_column(TABLE, "area_kind")
    op.drop_column(TABLE, "low_thickness_mm")
