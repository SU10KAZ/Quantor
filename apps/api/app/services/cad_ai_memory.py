"""Память ИИ-обводки CAD между листами одного проекта в рабочем пространстве."""

from __future__ import annotations

import hashlib
import math
import uuid
from collections.abc import Mapping, Sequence
from typing import Literal

from pydantic import ValidationError
from sqlalchemy import case, func, literal, or_, select
from sqlalchemy.dialects import postgresql as pg
from sqlalchemy.dialects.postgresql import Insert
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.cad_convert_hints import (
    MAX_HATCH_CLASSES,
    MAX_SIGNATURE_ID_LENGTH,
    CadHatchClass,
)
from app.models import CadRemark, CadReviewMemory, CadStyleMemory

_MIN_LESSON_LENGTH = 10
_MAX_LESSON_KEY_TEXT = 300
_SIGNATURES_SCHEMA = "quantor.cad_hatch_signatures.v1"
# Классы, допустимые CHECK `class_name_known` таблицы `cad_style_memory` (миграция 0056).
_MEMORY_CLASSES = ("masonry", "monolith", "ignore")


def _fmt_num(value: float, digits: int) -> str:
    # + 0.0 нормализует -0.0 в 0.0, чтобы ключ сигнатуры не зависел от знака нуля.
    return f"{round(float(value), digits) + 0.0:.{digits}f}"


def _as_finite_float(value: object) -> float | None:
    if isinstance(value, int | float) and not isinstance(value, bool):
        result = float(value)
        if math.isfinite(result):
            return result
    return None


def hatch_signature_key(
    color: Sequence[float], pen_pt: float, angle_deg: float, pitch_pt: float
) -> str:
    """Детерминированный SHA-256 от канонических параметров штриховки."""
    if len(color) != 3:
        raise ValueError("color должен содержать ровно 3 канала RGB")
    canonical = "|".join(
        (
            _fmt_num(color[0], 3),
            _fmt_num(color[1], 3),
            _fmt_num(color[2], 3),
            _fmt_num(pen_pt, 3),
            _fmt_num(angle_deg, 1),
            _fmt_num(pitch_pt, 2),
        )
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


def extract_hatch_signatures(
    raw_signatures: Mapping[str, object],
) -> list[tuple[str, str, dict[str, object]]]:
    """Извлекает валидные сигнатуры `kind == 'hatch'` из `hatch_signatures.json`."""
    if raw_signatures.get("schema") != _SIGNATURES_SCHEMA:
        return []
    raw_items = raw_signatures.get("signatures")
    if not isinstance(raw_items, list):
        return []
    extracted: list[tuple[str, str, dict[str, object]]] = []
    seen_ids: set[str] = set()
    for item in raw_items:
        if not isinstance(item, dict) or item.get("kind") != "hatch":
            continue
        sig_id = item.get("id")
        if (
            not isinstance(sig_id, str)
            or not (1 <= len(sig_id) <= MAX_SIGNATURE_ID_LENGTH)
            or sig_id in seen_ids
        ):
            continue
        raw_color = item.get("color")
        if not isinstance(raw_color, list | tuple) or len(raw_color) != 3:
            continue
        parsed_color = [_as_finite_float(c) for c in raw_color]
        if any(c is None or not (0.0 <= c <= 1.0) for c in parsed_color):
            continue
        color = [c for c in parsed_color if c is not None]
        pen_pt = _as_finite_float(item.get("pen_pt"))
        angle_deg = _as_finite_float(item.get("angle_deg"))
        pitch_pt = _as_finite_float(item.get("pitch_pt"))
        if pen_pt is None or angle_deg is None or pitch_pt is None:
            continue
        if pen_pt <= 0.0 or not (0.0 <= angle_deg < 180.0) or pitch_pt <= 0.0:
            continue
        sig_key = hatch_signature_key(color, pen_pt, angle_deg, pitch_pt)
        normalized_item: dict[str, object] = {
            **{str(k): v for k, v in item.items()},
            "color": color,
            "pen_pt": pen_pt,
            "angle_deg": angle_deg,
            "pitch_pt": pitch_pt,
        }
        seen_ids.add(sig_id)
        extracted.append((sig_key, sig_id, normalized_item))
    return extracted


def build_style_upsert_stmt(
    *,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
    item: CadHatchClass,
    source_job_id: uuid.UUID | None = None,
    verified: bool = False,
) -> Insert:
    """Строит PostgreSQL upsert для `cad_style_memory` с защитой подтверждённого класса."""
    sig_key = hatch_signature_key(item.color, item.pen_pt, item.angle_deg, item.pitch_pt)
    hatch_json: dict[str, object] = {
        "color": list(item.color),
        "pen_pt": item.pen_pt,
        "angle_deg": item.angle_deg,
        "pitch_pt": item.pitch_pt,
        "class": item.class_,
    }
    same_class = CadStyleMemory.class_name == item.class_
    if verified:
        if source_job_id is not None:
            same_source = CadStyleMemory.source_job_id == literal(
                source_job_id, type_=pg.UUID(as_uuid=True)
            )
            confirmations_expr = case(
                (same_class & same_source, CadStyleMemory.confirmations),
                (same_class, CadStyleMemory.confirmations + 1),
                else_=1,
            )
        else:
            confirmations_expr = case(
                (same_class, CadStyleMemory.confirmations),
                else_=1,
            )
        update_set: dict[str, object] = {
            "class_name": item.class_,
            "hatch_class_json": hatch_json,
            "confirmations": confirmations_expr,
            "verified": or_(CadStyleMemory.verified, literal(True)),
            "source_job_id": (
                literal(source_job_id, type_=pg.UUID(as_uuid=True))
                if source_job_id is not None
                else CadStyleMemory.source_job_id
            ),
            "updated_at": func.now(),
        }
    else:
        is_verified = CadStyleMemory.verified.is_(True)
        diff_and_verified = (CadStyleMemory.class_name != item.class_) & is_verified
        update_set = {
            "class_name": case(
                (diff_and_verified, CadStyleMemory.class_name),
                else_=literal(item.class_),
            ),
            "hatch_class_json": case(
                (is_verified, CadStyleMemory.hatch_class_json),
                else_=literal(hatch_json, type_=pg.JSONB),
            ),
            "confirmations": case(
                (same_class, CadStyleMemory.confirmations),
                (diff_and_verified, CadStyleMemory.confirmations),
                else_=1,
            ),
            "verified": case(
                (same_class, CadStyleMemory.verified),
                (diff_and_verified, CadStyleMemory.verified),
                else_=literal(False),
            ),
            "source_job_id": case(
                (is_verified, CadStyleMemory.source_job_id),
                else_=literal(source_job_id, type_=pg.UUID(as_uuid=True)),
            ),
            "updated_at": func.now(),
        }
    return (
        pg_insert(CadStyleMemory)
        .values(
            workspace_id=workspace_id,
            project_id=project_id,
            signature_key=sig_key,
            class_name=item.class_,
            hatch_class_json=hatch_json,
            confirmations=1,
            verified=verified,
            source_job_id=source_job_id,
        )
        .on_conflict_do_update(
            constraint="uq_cad_style_memory_ws_proj_sig",
            set_=update_set,
        )
    )


async def record_style_classes(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
    classes: Sequence[CadHatchClass],
    source_job_id: uuid.UUID | None = None,
    verified: bool = False,
) -> int:
    """Сохраняет или обновляет классы штриховок проекта в `cad_style_memory`."""
    recorded = 0
    for item in classes:
        if item.class_ not in _MEMORY_CLASSES:
            # `insulation` и `glazing` в память не пишутся: CHECK таблицы их не знает.
            continue
        stmt = build_style_upsert_stmt(
            workspace_id=workspace_id,
            project_id=project_id,
            item=item,
            source_job_id=source_job_id,
            verified=verified,
        )
        await session.execute(stmt)
        recorded += 1
    return recorded


def match_style_classes_from_rows(
    extracted: Sequence[tuple[str, str, dict[str, object]]],
    rows: Sequence[CadStyleMemory],
    *,
    project_id: uuid.UUID,
) -> tuple[list[CadHatchClass], bool]:
    """Подбирает классы штриховок только из памяти текущего проекта."""
    by_key = {row.signature_key: row.class_name for row in rows if row.project_id == project_id}

    matched: list[CadHatchClass] = []
    for sig_key, sig_id, item in extracted:
        if len(matched) >= MAX_HATCH_CLASSES:
            break
        chosen_class = by_key.get(sig_key)
        if chosen_class is None:
            continue
        try:
            hatch = CadHatchClass.model_validate(
                {
                    "signature_id": sig_id,
                    "color": item["color"],
                    "pen_pt": item["pen_pt"],
                    "angle_deg": item["angle_deg"],
                    "pitch_pt": item["pitch_pt"],
                    "class": chosen_class,
                }
            )
        except ValidationError:
            continue
        matched.append(hatch)

    fully_covered = bool(extracted) and len(matched) == len(extracted)
    return matched, fully_covered


async def lookup_style_classes(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
    raw_signatures: Mapping[str, object],
) -> tuple[list[CadHatchClass], bool]:
    """Ищет классы для всех штриховок вида в пределах проекта и пространства."""
    extracted = extract_hatch_signatures(raw_signatures)
    if not extracted:
        return [], False
    keys = list({sig_key for sig_key, _, _ in extracted})
    rows = list(
        await session.scalars(
            select(CadStyleMemory).where(
                CadStyleMemory.workspace_id == workspace_id,
                CadStyleMemory.project_id == project_id,
                CadStyleMemory.signature_key.in_(keys),
            )
        )
    )
    return match_style_classes_from_rows(extracted, rows, project_id=project_id)


def make_lesson_key(remark_type: str, lesson_text: str) -> str:
    """Стабильный SHA-256 ключ урока из типа замечания и нормализованного текста."""
    norm = " ".join(lesson_text.strip().lower().split())[:_MAX_LESSON_KEY_TEXT]
    return hashlib.sha256(f"{remark_type}:{norm}".encode()).hexdigest()


def build_review_lesson_upsert_stmt(
    *,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
    remark: CadRemark,
    lesson_text: str,
    outcome: Literal["confirmed", "rejected"] = "confirmed",
) -> Insert:
    """Строит PostgreSQL upsert для `cad_review_memory` с идемпотентностью по `source_remark_id`."""
    # В уникальном ограничении есть только пространство и ключ урока.
    lesson_key = f"{project_id}:{make_lesson_key(remark.type, lesson_text)}"
    return (
        pg_insert(CadReviewMemory)
        .values(
            workspace_id=workspace_id,
            project_id=project_id,
            remark_type=remark.type,
            lesson_key=lesson_key,
            lesson_text=lesson_text,
            outcome=outcome,
            occurrences=1,
            source_remark_id=remark.id,
        )
        .on_conflict_do_update(
            constraint="uq_cad_review_memory_ws_key",
            where=CadReviewMemory.project_id == project_id,
            set_={
                "outcome": outcome,
                "occurrences": case(
                    (CadReviewMemory.source_remark_id == remark.id, CadReviewMemory.occurrences),
                    else_=CadReviewMemory.occurrences + 1,
                ),
                "source_remark_id": remark.id,
                "updated_at": func.now(),
            },
        )
    )


async def record_lessons_from_remarks(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID | None,
    remarks: Sequence[CadRemark],
    outcome: Literal["confirmed", "rejected"] = "confirmed",
) -> int:
    """Сохраняет замечания длиной >= 10 символов как уроки в `cad_review_memory`."""
    if project_id is None:
        return 0
    recorded = 0
    for remark in remarks:
        if remark.workspace_id != workspace_id or remark.project_id != project_id:
            continue
        text = remark.comment.strip()
        if len(text) < _MIN_LESSON_LENGTH:
            continue
        stmt = build_review_lesson_upsert_stmt(
            workspace_id=workspace_id,
            project_id=project_id,
            remark=remark,
            lesson_text=text,
            outcome=outcome,
        )
        await session.execute(stmt)
        recorded += 1
    return recorded


async def fetch_relevant_lessons(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID | None,
    limit: int = 8,
) -> list[dict[str, object]]:
    """Возвращает частые и свежие уроки только из текущего проекта."""
    if project_id is None:
        return []
    key_prefix = f"{project_id}:"
    rows = await session.scalars(
        select(CadReviewMemory)
        .where(
            CadReviewMemory.workspace_id == workspace_id,
            CadReviewMemory.project_id == project_id,
            # У старых ключей при конфликте менялся проект, но сохранялся исходный текст.
            CadReviewMemory.lesson_key.startswith(key_prefix),
        )
        .order_by(
            CadReviewMemory.occurrences.desc(),
            CadReviewMemory.updated_at.desc(),
        )
        .limit(limit)
    )
    return [
        {
            "type": row.remark_type,
            "outcome": row.outcome,
            "occurrences": row.occurrences,
            "lesson": row.lesson_text,
            "same_project": True,
        }
        for row in rows
        if row.workspace_id == workspace_id
        and row.project_id == project_id
        and row.lesson_key.startswith(key_prefix)
    ]
