"""Сверка толщины плиты КР с отметками разреза той же сетки.

Утверждает толщину только собственное основание плиты на плане. Контракт разреза хранит отметки
без привязки к плитам, поэтому пара «верх — ожидаемый низ» лишь подкрепляет уже известное число:
статус она не меняет, а толщина из разности отметок не выводится никогда.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Literal, TypedDict

if TYPE_CHECKING:
    from app.contracts.cad_monolith import MonolithPlanPlate, MonolithSectionFile

# confirmed — своя подпись или участок плиты без оговорок;
# candidate — число есть, но основание неполное, см. `reason`;
# blocked — числа нет; conflict — основания спорят, число не выбирается.
Status = Literal["confirmed", "candidate", "blocked", "conflict"]
Box = tuple[float, float, float, float]

# Причины движка, при которых не доказана отметка плиты: сверять её с разрезом не с чем.
_TOP_UNPROVED = frozenset(
    {
        "ambiguous_levels",
        "ambiguous_title",
        "no_level",
        "no_title",
        "pack_levels_unread",
        "stamp_disputed",
    }
)


class PlateEvidence(TypedDict):
    mm: int | None
    candidate_mm: int | None
    source: str | None
    reason: str | None
    edge_confirmed: bool
    top_mm: int | None  # Своя отметка плиты; null — отметка известна только виду.
    label_pt: list[float] | None
    labels_mm: list[int]
    zones: list[int]
    unresolved: list[int]


class SectionEvidence(TypedDict):
    code: str
    supports: bool  # Обе отметки на месте. Принадлежность низа этой плите не доказана.
    page: int | None
    top_mm: int
    expected_bottom_mm: (
        int | None
    )  # Верх минус толщина плана, а не прочитанный низ плиты.
    top_boxes: list[list[float]]
    bottom_boxes: list[list[float]]


class Evidence(TypedDict):
    plate: PlateEvidence
    section: SectionEvidence


class Assessment(TypedDict):
    status: Status
    thickness_mm: int | None
    reason: str
    evidence: Evidence


def _conflict(plate: MonolithPlanPlate) -> str | None:
    """Спор оснований самой плиты. Подписи участков с основной толщиной не спорят."""
    if plate.reason == "labels_conflict":
        return "labels_conflict"
    if None not in (plate.mm, plate.candidate_mm) and plate.mm != plate.candidate_mm:
        return "candidate_mismatch"
    if plate.reason == "zone_labels":
        return None
    labels = set(plate.labels_mm)
    if len(labels) > 1 and not (plate.zones or plate.unresolved):
        return "labels_conflict"
    value = plate.mm or plate.candidate_mm
    return "label_mismatch" if value and labels and value not in labels else None


def _doubt(plate: MonolithPlanPlate) -> str | None:
    """Почему толщина плиты не утверждена; None — оговорок нет."""
    if not plate.confirmed:
        return "edge_unconfirmed"
    if plate.reason:
        return plate.reason
    if plate.mm is None:
        return "no_evidence"
    if plate.source is None:
        return "source_missing"
    if plate.source == "same_fill":
        return "same_fill"
    return "zones_unresolved" if plate.unresolved else None


def _pair(labels: dict[int, list[Box]], top_mm: int, bottom_mm: int) -> str:
    """Стоят ли обе отметки рядом в одних и тех же двух столбцах разреза."""
    upper, lower = labels[top_mm], labels.get(bottom_mm)
    if not lower:
        return "bottom_absent"
    if len(upper) != 2 or len(lower) != 2:
        return "pair_single"
    if not all(
        a[3] < b[1] and max(a[0], b[0]) < min(a[2], b[2])
        for a, b in zip(upper, lower, strict=True)
    ):
        return "pair_misaligned"
    if any(bottom_mm < z < top_mm for z in labels):
        return "pair_interrupted"
    return "pair_matches"


def _section(
    plate: MonolithPlanPlate,
    top_mm: int,
    value: int | None,
    section: MonolithSectionFile | None,
) -> SectionEvidence:
    bottom = None if value is None else top_mm - value
    labels = section.labels if section else {}
    if section is None:
        code = "section_missing"
    elif plate.reason in _TOP_UNPROVED:
        code = "top_unproved"
    elif plate.top_mm not in (None, top_mm):
        code = "top_differs"
    elif not labels.get(top_mm):
        code = "top_absent"
    elif bottom is None:
        # Ближайшая отметка ниже может быть чужой плитой, полом или приямком.
        code = "thickness_unknown"
    else:
        code = _pair(labels, top_mm, bottom)
    return {
        "code": code,
        "supports": code == "pair_matches",
        "page": section.page if section else None,
        "top_mm": top_mm,
        "expected_bottom_mm": bottom,
        "top_boxes": [list(box) for box in labels.get(top_mm, [])],
        "bottom_boxes": []
        if bottom is None
        else [list(box) for box in labels.get(bottom, [])],
    }


def assess_plate(
    plate: MonolithPlanPlate, top_mm: int, section: MonolithSectionFile | None
) -> Assessment:
    """Оценка толщины плиты с верхом `top_mm`; `section` — только разрез той же сетки."""
    value = plate.mm or plate.candidate_mm
    status: Status
    if conflict := _conflict(plate):
        status, reason, value = "conflict", conflict, None
    elif doubt := _doubt(plate):
        status, reason = "blocked" if value is None else "candidate", doubt
    else:
        status, reason = "confirmed", f"source_{plate.source}"
    return {
        "status": status,
        "thickness_mm": value,
        "reason": reason,
        "evidence": {
            "plate": {
                "mm": plate.mm,
                "candidate_mm": plate.candidate_mm,
                "source": plate.source,
                "reason": plate.reason,
                "edge_confirmed": plate.confirmed,
                "top_mm": plate.top_mm,
                # Копии: правка ответа не должна портить исходный контракт.
                "label_pt": None if plate.label_pt is None else list(plate.label_pt),
                "labels_mm": list(plate.labels_mm),
                "zones": list(plate.zones),
                "unresolved": list(plate.unresolved),
            },
            "section": _section(plate, top_mm, value, section),
        },
    }
