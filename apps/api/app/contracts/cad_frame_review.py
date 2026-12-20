"""Локальная повторная обводка замечаний КР. Результат только для сравнения."""

from itertools import pairwise
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, field_validator, model_validator

MAX_FRAMES = 64
MAX_REPORT_BYTES = 1024 * 1024

type _Coordinate = Annotated[float, Field(strict=True, allow_inf_nan=False, ge=0)]
type _Point = tuple[_Coordinate, _Coordinate]
type _Ring = Annotated[list[_Point], Field(min_length=4, max_length=2049)]
type _Polygon = Annotated[list[_Ring], Field(min_length=1, max_length=64)]
type _Index = Annotated[int, Field(strict=True, ge=0, lt=MAX_FRAMES)]
type _MaskId = Annotated[str, Field(min_length=1, max_length=256)]


class _Record(BaseModel):
    model_config = ConfigDict(extra="forbid")


class CadFrameReviewCreate(_Record):
    snapshot_id: UUID
    expected_updated_at: AwareDatetime


class CadFrameOwner(_Record):
    id: _MaskId
    ring: int = Field(strict=True, ge=1, lt=64)
    original: _Polygon


class _Proposal(_Record):
    check: Literal["geometry-verified"]
    source: str = Field(min_length=1, max_length=140)
    pdf: str = Field(pattern=r"^[0-9a-f]{64}$")
    publication: UUID
    revision: UUID
    updated_at: AwareDatetime = Field(alias="updatedAt")
    page: int = Field(strict=True, gt=0)
    size: _Point
    rotation: Literal[0, 90, 180, 270]
    index: _Index
    frame: tuple[_Coordinate, _Coordinate, _Coordinate, _Coordinate]
    mask_id: _MaskId = Field(alias="maskId")
    original: _Polygon
    variant: _Polygon


class CadFrameEdge(_Proposal):
    format: Literal["review.geometry.v1"] = Field(alias="schema")
    kind: Literal["slab", "foundation"]


class CadFrameHole(_Proposal):
    format: Literal["review.hole.v1"] = Field(alias="schema")
    kind: Literal["slab_hole"]
    comment: str = Field(min_length=1, max_length=1000)
    risks: list[Literal["ink", "seam"]] = Field(max_length=2)
    owner: CadFrameOwner


class CadFrameTrial(_Record):
    review_only: Literal[True]
    accepted: Literal[False]
    proposal: CadFrameEdge | CadFrameHole = Field(discriminator="format")

    @field_validator("review_only", "accepted", mode="before")
    @classmethod
    def boolean_only(cls, value: object) -> bool:
        if not isinstance(value, bool):
            raise ValueError("Для признака примерки требуется логическое значение")
        return value

    @model_validator(mode="after")
    def check_polygons(self) -> "CadFrameTrial":
        p = self.proposal
        polygons = [p.original, p.variant]
        if isinstance(p, CadFrameHole):
            polygons.append(p.owner.original)
            rectangle = p.variant[0]
            if (
                len(p.original) != 1
                or len(rectangle) != 5
                or len(set(rectangle)) != 4
                or len({x for x, _ in rectangle}) != 2
                or len({y for _, y in rectangle}) != 2
                or any(x != u and y != v for (x, y), (u, v) in pairwise(rectangle))
                or p.owner.ring >= len(p.owner.original)
                or len(set(p.risks)) != len(p.risks)
            ):
                raise ValueError("Проверьте вырез и его плиту")
            opening = p.owner.original[p.owner.ring][:-1]
            hole = p.original[0][:-1]
            start = opening.index(hole[0])
            if len(hole) != len(opening) or not any(
                all(pt == opening[(start + step * i) % len(opening)] for i, pt in enumerate(hole))
                for step in (1, -1)
            ):
                raise ValueError("Вырез не совпадает с кольцом плиты")
        for polygon in polygons:
            if sum(map(len, polygon)) > 2049 or any(r[0] != r[-1] for r in polygon):
                raise ValueError("Проверьте размер и замыкание контура")
        if p.original[1:] != p.variant[1:] or p.original == p.variant:
            raise ValueError("Нужна локальная правка одного кольца")
        return self


class CadFrameHold(_Record):
    index: _Index
    reason: str = Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")


class FrameReport(_Record):
    entries: list[CadFrameTrial] = Field(max_length=MAX_FRAMES)
    holds: list[CadFrameHold] = Field(max_length=MAX_FRAMES)

    def has_holes(self) -> bool:
        return any(isinstance(entry.proposal, CadFrameHole) for entry in self.entries)

    @model_validator(mode="after")
    def check_indices(self) -> "FrameReport":
        indices = [e.proposal.index for e in self.entries] + [h.index for h in self.holds]
        holes = [e.proposal.mask_id for e in self.entries if isinstance(e.proposal, CadFrameHole)]
        if sorted(indices) != list(range(len(indices))) or len(set(holes)) != len(holes):
            raise ValueError("Неоднозначная связь с замечанием")
        return self


class CadFrameReviewRead(FrameReport):
    status: Literal["unavailable", "idle", "queued", "running", "failed", "ready"]

    @model_validator(mode="after")
    def check_status(self) -> "CadFrameReviewRead":
        if (self.status == "ready") != bool(self.entries or self.holds):
            raise ValueError("Только готовый отчёт содержит результаты проверки")
        return self
