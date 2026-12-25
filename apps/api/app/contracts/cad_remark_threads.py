"""Контракты общего списка замечаний CAD проекта, исполнителя и переписки (ADR-0066)."""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.contracts.cad import MAX_COMMENT_LENGTH, CadBboxPt, CadRemarkStatus, CadRemarkType

CadRemarkAction = Literal["comment", "assign", "fixed", "returned", "close", "reopen"]
CadRemarkEventKind = Literal["comment", "assigned", "fixed", "returned", "closed", "reopened"]


class CadRemarkAssigneeRead(BaseModel):
    """Кого можно назначить исполнителем. E-mail не отдаётся."""

    id: UUID
    name: str


class CadRemarkListItem(BaseModel):
    """Действующая строка замечания и его нить."""

    revision_id: UUID
    document: str
    page_index: int
    view: int
    job_id: UUID
    attempt: int
    sheet_label: str
    remark_key: str
    type: CadRemarkType
    comment: str
    reviewer: str
    # «Исправлено, сверьте» - это `status = open` с заполненным `fixed_at`.
    status: CadRemarkStatus
    bbox_pt: CadBboxPt
    created_at: datetime
    updated_at: datetime
    carried: bool
    assignee: CadRemarkAssigneeRead | None
    fixed_at: datetime | None
    fixed_by_name: str | None
    comments_count: int
    last_event_at: datetime | None


class CadRemarkCounts(BaseModel):
    """`open`, `fixed`, `closed` не пересекаются и вместе дают весь список."""

    # Открытые без отметки «Исправлено».
    open: int
    # Открытые с отметкой: ждут сверки.
    fixed: int
    closed: int
    # Из `open`: назначены на спрашивающего.
    mine_open: int


class CadRemarkListRead(BaseModel):
    items: list[CadRemarkListItem]
    counts: CadRemarkCounts


class CadRemarkEventRead(BaseModel):
    id: UUID
    kind: CadRemarkEventKind
    # У `assigned` - имя исполнителя (пусто - исполнитель снят), у остальных - текст человека.
    text: str | None
    author_id: UUID | None
    author_name: str
    created_at: datetime


class CadRemarkActionWrite(BaseModel):
    """Действие над замечанием; автора берёт сервер из сеанса.

    `comment` требует `text`. `assign` требует поле `assignee_id` (`null` - снять исполнителя) и
    не принимает `text`. Остальные действия принимают необязательный `text`.
    """

    model_config = ConfigDict(extra="forbid")

    action: CadRemarkAction
    text: str | None = Field(default=None, max_length=MAX_COMMENT_LENGTH)
    assignee_id: UUID | None = None

    @model_validator(mode="after")
    def _fields_match_action(self) -> CadRemarkActionWrite:
        if self.text is not None:
            if "\x00" in self.text:
                raise ValueError("в тексте недопустимый символ")
            self.text = self.text.strip() or None
        if self.action == "assign":
            if "assignee_id" not in self.model_fields_set:
                raise ValueError("assign требует assignee_id (null - снять исполнителя)")
            if self.text is not None:
                raise ValueError("assign не принимает text")
        elif self.assignee_id is not None:
            raise ValueError("assignee_id допустим только у assign")
        if self.action == "comment" and self.text is None:
            raise ValueError("comment требует text")
        return self
