"""Офлайн-скрининг плит без зависимости от портала; не расчёт несущей способности."""

from .contracts import (
    DEFAULT_SUPPORT_GAP_TOLERANCE_M,
    LEGAL_DISCLAIMER,
    LINEAR_DEFLECTION_SPAN_LIMIT,
    SCHEMA_VERSION,
    AuditStatus,
    MeshSpec,
    OpeningSpec,
    PlateSpec,
    Point2D,
    SolveMetrics,
    StructuralAuditResult,
    SupportAuditEntry,
    SupportAuditReport,
    SupportKind,
    SupportSpec,
    SupportStatus,
    check_linear_range,
)
from .support_gate import audit_supports, point_to_segment_distance_m

__all__ = [
    "DEFAULT_SUPPORT_GAP_TOLERANCE_M",
    "LEGAL_DISCLAIMER",
    "LINEAR_DEFLECTION_SPAN_LIMIT",
    "SCHEMA_VERSION",
    "AuditStatus",
    "MeshSpec",
    "OpeningSpec",
    "PlateSpec",
    "Point2D",
    "SolveMetrics",
    "StructuralAuditResult",
    "SupportAuditEntry",
    "SupportAuditReport",
    "SupportKind",
    "SupportSpec",
    "SupportStatus",
    "audit_supports",
    "check_linear_range",
    "point_to_segment_distance_m",
]
