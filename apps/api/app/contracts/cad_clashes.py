"""Коллизии АР и КР (ADR-0080). Отчёт для проверки проектировщиком."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.services.monolith_pairs import HoldReason as HoldReason
from app.services.plan_raster import Shape

Box = tuple[float, float, float, float]


class ClashSeverity(StrEnum):
    BLOCKER = "blocker"
    MAJOR = "major"
    MINOR = "minor"
    INFO = "info"


class RegistrationStatus(StrEnum):
    PROVEN = "PROVEN"
    HOLD_DO_NOT_GUESS = "HOLD_DO_NOT_GUESS"


class ClashType(StrEnum):
    MONOLITH_CONCRETE_OFFSET = "MONOLITH_CONCRETE_OFFSET"
    MASONRY_IN_KR_CONCRETE = "MASONRY_IN_KR_CONCRETE"
    MASONRY_UNSUPPORTED = "MASONRY_UNSUPPORTED"
    AXIS_OFFSET = "AXIS_OFFSET"
    LEVEL_OR_SLAB_THICKNESS_MISMATCH = "LEVEL_OR_SLAB_THICKNESS_MISMATCH"
    KR_OLDER_THAN_AR = "KR_OLDER_THAN_AR"
    DOOR_IN_KR_CONCRETE = "DOOR_IN_KR_CONCRETE"
    DOOR_OPENING_MISMATCH = "DOOR_OPENING_MISMATCH"
    SHAFT_BLOCKED_BY_SLAB = "SHAFT_BLOCKED_BY_SLAB"
    SHAFT_VERTICAL_DISCONTINUITY = "SHAFT_VERTICAL_DISCONTINUITY"
    STAIR_OPENING_MISMATCH = "STAIR_OPENING_MISMATCH"
    OPENING_LEVEL_MISMATCH = "OPENING_LEVEL_MISMATCH"


@dataclass(frozen=True, slots=True)
class Beam:
    shape: Shape
    bottom_mm: float | None = None
    global_id: str | None = None


@dataclass(frozen=True, slots=True)
class Opening:
    shape: Shape
    width_mm: float | None = None
    height_mm: float | None = None
    sill_mm: float | None = None
    head_mm: float | None = None
    global_id: str | None = None
    door: bool = True


@dataclass(frozen=True, slots=True)
class Shaft:
    key: str
    shape: Shape
    missing_slab_openings: tuple[str, ...] = ()
    global_id: str | None = None


@dataclass(frozen=True, slots=True)
class Stair:
    shape: Shape
    clearance_mm: float | None = None
    global_id: str | None = None


@dataclass(frozen=True, slots=True)
class FloorElements:
    openings: tuple[Opening, ...] = ()
    kr_openings: tuple[Opening, ...] = ()
    shafts: tuple[Shaft, ...] = ()
    stairs: tuple[Stair, ...] = ()
    # Балки и низ перекрытия над проёмами. Плита на отметке этажа лежит под ними.
    beams: tuple[Beam, ...] = ()
    soffit_mm: float | None = None
    masonry_mm: tuple[int | None, ...] = ()
    invalid_extent: bool = False
    skipped: tuple[tuple[ClashType, str], ...] = ()


class ClashStatus(StrEnum):
    CONFIRMED = "confirmed"
    HOLD = "hold"
    SKIPPED_NO_INPUT = "skipped_no_input"


class ClashDecisionState(StrEnum):
    DRAFT = "draft"
    PROMOTED = "promoted"
    DISMISSED = "dismissed"


class _Location(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    floor_label: str
    group_key: str
    elevation_mm: int | None
    # Адрес содержит ревизию и вид. У несверенного этажа лист может быть неизвестен.
    ar_sheet_ref: str | None
    kr_sheet_ref: str | None


class ClashItemRead(_Location):
    clash_id: str = Field(pattern=r"^CL-[0-9]{4,}$")
    clash_fingerprint: str = Field(pattern=r"^[0-9a-f]{24}$")
    clash_type: ClashType
    severity: ClashSeverity
    status: Literal[ClashStatus.CONFIRMED] = ClashStatus.CONFIRMED
    registration_status: Literal[RegistrationStatus.PROVEN] = RegistrationStatus.PROVEN
    axes_label: str | None = None
    cx_mm: float
    cy_mm: float
    bbox_mm: Box | None = None
    ar_bbox_pt: Box | None = None
    kr_bbox_pt: Box | None = None
    measured_value: float | None = None
    tolerance_value: float | None = None
    area_m2: float | None = None
    global_id_ar: str | None = None
    global_id_kr: str | None = None
    description: str
    recommendation: str
    decision_state: ClashDecisionState = ClashDecisionState.DRAFT
    previous_fingerprint: str | None = None

    @field_validator("global_id_ar", "global_id_kr", mode="before")
    @classmethod
    def valid_ifc_guid(cls, value: object) -> str | None:
        if isinstance(value, str) and re.fullmatch(r"[0-3][0-9A-Za-z_$]{21}", value):
            return value
        return None


class ClashHoldEntryRead(_Location):
    registration_status: Literal[RegistrationStatus.HOLD_DO_NOT_GUESS] = (
        RegistrationStatus.HOLD_DO_NOT_GUESS
    )
    status: Literal[ClashStatus.HOLD] = ClashStatus.HOLD
    reason: HoldReason
    detail: str


class ClashSkippedCheckRead(_Location):
    clash_type: ClashType
    status: Literal[ClashStatus.SKIPPED_NO_INPUT] = ClashStatus.SKIPPED_NO_INPUT
    reason: Literal["SKIPPED_NO_INPUT"] = "SKIPPED_NO_INPUT"
    detail: str


class ClashSummaryRead(BaseModel):
    proven_floors: int
    held_floors: int
    # None — нет проверенных этажей. По типу ноль возможен только после полной проверки.
    confirmed: int | None
    by_type: dict[ClashType, int | None]
    by_severity: dict[ClashSeverity, int]


class ClashInputSnapshotRead(BaseModel):
    input_counts: list[int] = Field(default_factory=list)
    ar_revision_ids: list[UUID] = Field(default_factory=list)
    kr_revision_ids: list[UUID] = Field(default_factory=list)


class ClashReportRead(BaseModel):
    schema_version: Literal["cad_clash_report.v1"] = "cad_clash_report.v1"
    submission_ready: Literal[False] = False
    stale: bool = False
    stored_version: Literal[1] = 1
    project_id: UUID
    computed_at: datetime | None = None
    inputs: ClashInputSnapshotRead
    summary: ClashSummaryRead
    clashes: list[ClashItemRead]
    holds: list[ClashHoldEntryRead]
    skipped_checks: list[ClashSkippedCheckRead]
    notes: list[str] = Field(default_factory=list)
