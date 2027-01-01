"""Фасады v2. Элементы, замечания, легенда и привязки к зданию (ADR-0082)."""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision: str = "0073_cad_facades_v2"
down_revision: str | None = "0072_cad_vor_group_key_128"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_VIEWS = "cad_facade_views"
_LEGEND = "cad_facade_legend_items"
_BINDINGS = "cad_facade_bindings"


def upgrade() -> None:
    op.add_column(_VIEWS, sa.Column("elements_v2", JSONB(), nullable=True))
    op.add_column(_VIEWS, sa.Column("issues_v2", JSONB(), nullable=True))
    op.create_table(
        _LEGEND,
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "workspace_id",
            sa.Uuid(),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "project_id",
            sa.Uuid(),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "job_id", sa.Uuid(), sa.ForeignKey("jobs.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("revision_id", sa.Uuid(), nullable=False),
        sa.Column("legend_key", sa.Text(), nullable=False),
        sa.Column("label", sa.Text(), nullable=False),
        sa.Column("system", sa.String(32), nullable=False),
        sa.Column("material_label", sa.Text(), nullable=False),
        sa.Column("hatch_signature", JSONB()),
        sa.Column("fill_rgb", JSONB()),
        sa.Column("finish_thickness_mm", sa.Float()),
        sa.Column("reveal_depth_mm", sa.Float()),
        sa.Column("source_kind", sa.String(24), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("decided_by", sa.Uuid()),
        sa.Column("decided_at", sa.DateTime(timezone=True)),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint("job_id", "legend_key"),
        sa.CheckConstraint(
            "system in ('nvf', 'sftk', 'brick', 'panel', 'stucco', 'metal_cassette', "
            "'stone', 'unknown')",
            name="system_known",
        ),
        sa.CheckConstraint("finish_thickness_mm > 0", name="positive_finish_thickness"),
        sa.CheckConstraint("reveal_depth_mm > 0", name="positive_reveal_depth"),
        sa.CheckConstraint(
            "source_kind in ('observed', 'matched_legend', 'manual_override')",
            name="source_kind_known",
        ),
        sa.CheckConstraint("status in ('candidate', 'accepted', 'rejected')", name="status_known"),
    )
    op.create_index(
        "ix_cad_facade_legend_items_project_revision", _LEGEND, ["project_id", "revision_id"]
    )
    op.create_table(
        _BINDINGS,
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "workspace_id",
            sa.Uuid(),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "project_id",
            sa.Uuid(),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "facade_view_id",
            sa.Uuid(),
            sa.ForeignKey("cad_facade_views.id", ondelete="CASCADE"),
            nullable=False,
            unique=True,
        ),
        sa.Column("group_key", sa.Text()),
        sa.Column("binding_status", sa.String(16), nullable=False),
        sa.Column("orientation_deg", sa.Float()),
        sa.Column("axis_transform", JSONB()),
        sa.Column("segments", JSONB()),
        sa.Column("depth_planes", JSONB()),
        sa.Column("storey_alignment", JSONB()),
        sa.Column("covered_edge_ids", JSONB()),
        sa.Column("issues", JSONB()),
        sa.Column("decided_by", sa.Uuid()),
        sa.Column("decided_at", sa.DateTime(timezone=True)),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint(
            "binding_status in ('linked', 'weak', 'ambiguous', 'unlinked', 'conflict', 'manual')",
            name="binding_status_known",
        ),
    )
    op.create_index(
        "ix_cad_facade_bindings_project_status", _BINDINGS, ["project_id", "binding_status"]
    )


def downgrade() -> None:
    op.drop_index("ix_cad_facade_bindings_project_status", table_name=_BINDINGS)
    op.drop_table(_BINDINGS)
    op.drop_index("ix_cad_facade_legend_items_project_revision", table_name=_LEGEND)
    op.drop_table(_LEGEND)
    op.drop_column(_VIEWS, "issues_v2")
    op.drop_column(_VIEWS, "elements_v2")
