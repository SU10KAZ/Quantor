"""Слияние двух веток миграций: листы-источники расчёта и гидроизоляция

Revision ID: 0070_merge_sources_wp
Revises: 0067_tender_calc_sources, 0069_cad_underground
Create Date: 2026-12-28

Обе ветки начаты от 0066 независимо и меняют разные таблицы. Своих изменений схемы здесь нет:
база на любой из веток доходит до общей вершины обычным `upgrade head`.
"""

from __future__ import annotations

from collections.abc import Sequence

revision: str = "0070_merge_sources_wp"
down_revision: str | Sequence[str] | None = ("0067_tender_calc_sources", "0069_cad_underground")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass
