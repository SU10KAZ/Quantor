"""Промежуточные ответы по опубликованным контурам, без смены статуса листа."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

revision = "0070_cad_guide_progress"
down_revision = "0069_cad_underground"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("cad_monolith_sheets", sa.Column("guide_progress", pg.JSONB(), nullable=True))


def downgrade() -> None:
    op.drop_column("cad_monolith_sheets", "guide_progress")
