"""Расширение ключа группы в связях ВОР до 128 символов."""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0072_cad_vor_group_key_128"
down_revision: str | None = "0071_cad_clash_decisions"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    name = op.f("ck_cad_vor_links_group_key_length")
    op.drop_constraint(name, "cad_vor_links", type_="check")
    op.alter_column(
        "cad_vor_links",
        "group_key",
        existing_type=sa.String(64),
        type_=sa.String(128),
        existing_nullable=False,
    )
    op.create_check_constraint(name, "cad_vor_links", "char_length(group_key) between 3 and 128")


def downgrade() -> None:
    name = op.f("ck_cad_vor_links_group_key_length")
    op.drop_constraint(name, "cad_vor_links", type_="check")
    # Проверяем длину до сужения столбца. При длинных ключах транзакция откатится без обрезки.
    op.create_check_constraint(name, "cad_vor_links", "char_length(group_key) between 3 and 64")
    op.alter_column(
        "cad_vor_links",
        "group_key",
        existing_type=sa.String(128),
        type_=sa.String(64),
        existing_nullable=False,
    )
