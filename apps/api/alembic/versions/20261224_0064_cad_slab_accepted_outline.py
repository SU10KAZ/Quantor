"""Контур плиты, принятый человеком: принятие действует, пока контур не изменился (ADR-0038)."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

revision = "0064_cad_slab_accepted_outline"
down_revision = "0063_cad_review_frames"
branch_labels = None
depends_on = None

_TABLE = "cad_construction_props"


def upgrade() -> None:
    op.add_column(_TABLE, sa.Column("accepted_outline", pg.JSONB, nullable=True))


def downgrade() -> None:
    op.drop_column(_TABLE, "accepted_outline")
