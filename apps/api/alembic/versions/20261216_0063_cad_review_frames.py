"""Комментарии приёмки к рамкам на исходной странице КР."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

revision = "0063_cad_review_frames"
down_revision = "0062_cad_raster_modes"
branch_labels = None
depends_on = None

_TABLE = "cad_monolith_sheets"


def upgrade() -> None:
    op.add_column(
        _TABLE,
        sa.Column("review_frames", pg.JSONB, nullable=False, server_default=sa.text("'[]'::jsonb")),
    )
    op.create_check_constraint(
        "review_frames_is_array", _TABLE, "jsonb_typeof(review_frames) = 'array'"
    )


def downgrade() -> None:
    op.drop_column(_TABLE, "review_frames")
