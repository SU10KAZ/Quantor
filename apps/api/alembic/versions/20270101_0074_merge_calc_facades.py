"""Слияние веток: листы-источники расчётов и фасады.

Revision ID: 0074_merge_calc_facades
Revises: 0070_merge_sources_wp, 0073_cad_facades_v2
Create Date: 2027-01-01
"""

from collections.abc import Sequence

revision: str = "0074_merge_calc_facades"
down_revision: str | Sequence[str] | None = ("0070_merge_sources_wp", "0073_cad_facades_v2")
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Схема не меняется: обе ветки уже накатили своё."""


def downgrade() -> None:
    """Схема не меняется."""
