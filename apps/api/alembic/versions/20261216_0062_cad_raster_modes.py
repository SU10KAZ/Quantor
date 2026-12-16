"""Отличать смешанный лист и единый растр от векторной заливки КР."""

from alembic import op

revision = "0062_cad_raster_modes"
down_revision = "0061_cad_draft_heights"
branch_labels = None
depends_on = None

_TABLE = "cad_monolith_sheets"
_CHECK = "ck_cad_monolith_sheets_extraction_mode_known"
_OLD = "'vector_hatch', 'vector_legend', 'vector_fill', 'revit_raster_tiles'"


def upgrade() -> None:
    op.drop_constraint(op.f(_CHECK), _TABLE, type_="check")
    op.create_check_constraint(
        op.f(_CHECK), _TABLE, f"extraction_mode in ({_OLD}, 'single_raster', 'mixed')"
    )


def downgrade() -> None:
    # В прежней схеме эти листы сохранялись по общему правилу для типа плана.
    op.execute(
        "UPDATE cad_monolith_sheets SET extraction_mode = CASE"
        " WHEN sheet_kind IN ('horizontal', 'foundation') THEN 'vector_fill'"
        " ELSE 'vector_hatch' END WHERE extraction_mode IN ('single_raster', 'mixed')"
    )
    op.drop_constraint(op.f(_CHECK), _TABLE, type_="check")
    op.create_check_constraint(op.f(_CHECK), _TABLE, f"extraction_mode in ({_OLD})")
