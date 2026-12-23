"""Автономная сверка локальных сеток в одном PDF. Не выдаёт разрешений на 3D."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from itertools import pairwise

Point = tuple[float, float]
Bounds = tuple[float, float, float, float]
Axis = tuple[tuple[str, float], ...]


@dataclass(frozen=True)
class Section:
    label: str
    left: str
    right: str
    bottom: str
    top: str


_DASH = r"[-‐‑‒–—−­]"


def _codes(value: str) -> list[str]:
    return re.findall(
        rf"(?<!\S)\d+(?:/\d+)*-П-КР\d+(?:[.-]\d+)*(?!\S)(?!\s*(?:{_DASH}|[./]|\d))",
        value.upper(),
    )


def _same_code(a: str, b: str, *, required: bool) -> bool:
    codes = _codes(a)
    if codes != _codes(b) or len(codes) > 1 or (required and not codes):
        return False
    return all(
        len(re.findall(r"(?<!\w)К\s*Р(?=\s*\d|\b)", s, re.I)) == len(codes)
        and len(re.findall(rf"{_DASH}\s*П\s*{_DASH}\s*К\s*Р", s, re.I)) == len(codes)
        for s in (a, b)
    )


def explicit_building(cover: str, stamp: str) -> str | None:
    """Текстовый свидетель; сам по себе не связывает сетку с корпусом."""

    def named(text: str) -> str | None:
        if len(re.findall(r"\bкорпус\w*\b", text, re.IGNORECASE)) != 1 or re.search(
            r"\b(?:секци\w*|блок\w*|\d+с)\b", text, re.IGNORECASE
        ):
            return None
        match = re.search(
            r"\bкорпус[ \t\u00a0\u202f]*№?[ \t\u00a0\u202f]*(\d+(?:\.\d+)*[а-я]?)(?=\s|$)",
            text.casefold(),
        )
        if not match or re.match(
            rf"[\s\u200b\ufeff]*(?:[.,/+;№]|{_DASH}|\d|(?:и|или)(?:\b|(?=\d))|[а-я]\b)",
            text[match.end() :],
            re.IGNORECASE,
        ):
            return None
        return match[1]

    label = named(cover)
    return (
        label
        if label and label == named(stamp) and _same_code(cover, stamp, required=False)
        else None
    )


def sheet_identity(cover: str, stamp: str, title: str, kind: str) -> tuple[str, int] | None:
    """Строгий профиль одиночного дома. Штамп не источник размеров."""

    def compact(value: str) -> str:
        return re.sub(r"\s", "", value).casefold()

    def heights(value: str) -> list[str]:
        return re.findall(r"[+-]\d+[.]\d{3}\b", value.replace(",", "."))

    def identities(value: str) -> list[str]:
        return [
            compact(m)
            for m in re.findall(
                r'"Жилой\s+дом\s+[^"]+"\s+по\s+адресу:[^"]+?стр\.\s*\d+(?=\.?(?:\s|$))',
                value,
                re.IGNORECASE,
            )
        ]

    code = _codes(stamp)
    identity = identities(stamp)
    topic = {"horizontal": "горизонтальных", "vertical": "вертикальных"}.get(kind)
    levels = heights(title)
    if (
        len(code) != 1
        or len(identity) != 1
        or not topic
        or re.search(r"\b(?:фрагмент\w*|разрез\w*|корпус\w*|секци\w*)\b", title, re.IGNORECASE)
        or re.search(
            r"\b(?:корпус\w*|секци\w*|\d+с)\b", f"{cover}\n{stamp}\n{title}", re.IGNORECASE
        )
        or identities(cover) != identity
        or not _same_code(cover, stamp, required=True)
        or any(topic not in text for text in (stamp, title))
        or len(levels) != 1
        or heights(stamp) != levels
    ):
        return None
    return compact(identity[0] + "|" + code[0]), round(float(levels[0]) * 1000)


@dataclass(frozen=True)
class Plan:
    pdf_sha256: str
    page: int
    stamp: str
    kind: str
    elevation_mm: int
    x: Axis
    y: Axis
    x_dimensions: tuple[int, ...]
    y_dimensions: tuple[int, ...]
    sections: tuple[Section, ...]
    mm_per_pt: float
    holds: tuple[str, ...]


def inside(box: Bounds, outer: Bounds) -> bool:
    x, y, u, v = box
    a, b, c, d = outer
    return a <= x < u <= c and b <= y < v <= d


def touches(a: Bounds, b: Bounds) -> bool:
    return a[0] <= b[2] and b[0] <= a[2] and a[1] <= b[3] and b[1] <= a[3]


def check(plan: Plan) -> tuple[str, ...]:
    issues = list(plan.holds)
    if not re.fullmatch("[a-f0-9]{64}", plan.pdf_sha256) or not plan.stamp.strip() or plan.page < 1:
        issues.append("identity")
    if plan.kind not in ("horizontal", "vertical"):
        issues.append("kind")
    k = plan.mm_per_pt
    if not math.isfinite(k) or k <= 0:
        issues.append("scale")
    for row, dimensions, sign in (
        (plan.x, plan.x_dimensions, 1),
        (plan.y, plan.y_dimensions, -1),
    ):
        if len(row) < 3 or len(dict(row)) != len(row) or len(dimensions) != len(row) - 1:
            issues.append("incomplete_chain")
            continue
        for ((name, a), (other, b)), size in zip(pairwise(row), dimensions, strict=True):
            if not name or not other or not math.isfinite(a + b) or (b - a) * sign <= 0:
                issues.append("direction")
            if size <= 0 or not math.isclose((b - a) * sign * k, size, rel_tol=0.005):
                issues.append("dimension_conflict")
    if dict(plan.x).keys() & dict(plan.y).keys():
        issues.append("repeated_mark")
    if not plan.sections or len({s.label for s in plan.sections}) != len(plan.sections):
        issues.append("section_identity")
    previous = -math.inf
    for s in plan.sections:
        try:
            a, b, c, d = limits(plan, s)
        except KeyError:
            issues.append("unknown_control")
            continue
        if not s.label or a < previous or a >= c or b >= d:
            issues.append("section_order")
        previous = c
    return tuple(dict.fromkeys(issues))


def limits(plan: Plan, section: Section) -> Bounds:
    x, y = dict(plan.x), dict(plan.y)
    return x[section.left], y[section.top], x[section.right], y[section.bottom]


def compare(slab: Plan, vertical: Plan) -> tuple[str, ...]:
    """Сопоставление без подгонки. Между видами разрешён только перенос."""
    issues = [*check(slab), *check(vertical)]
    if (slab.kind, vertical.kind) != (
        "horizontal",
        "vertical",
    ) or slab.page == vertical.page:
        issues.append("roles")
    if (slab.pdf_sha256, slab.stamp, slab.elevation_mm) != (
        vertical.pdf_sha256,
        vertical.stamp,
        vertical.elevation_mm,
    ):
        issues.append("different_source_or_level")
    if slab.sections != vertical.sections:
        issues.append("different_key_plan")
    if (slab.x_dimensions, slab.y_dimensions) != (
        vertical.x_dimensions,
        vertical.y_dimensions,
    ):
        issues.append("different_chain")
    if not math.isclose(slab.mm_per_pt, vertical.mm_per_pt, rel_tol=0.001):
        issues.append("different_scale")
    for first, second in ((slab.x, vertical.x), (slab.y, vertical.y)):
        if not first or [s for s, _ in first] != [s for s, _ in second]:
            issues.append("different_labels")
            continue
        shift = second[0][1] - first[0][1]
        if any(abs(v - u - shift) > 0.5 for (_, u), (_, v) in zip(first, second, strict=True)):
            issues.append("control_residual")
    return tuple(dict.fromkeys(issues))


def owners(plans: tuple[Plan, ...], vertical: Plan, bounds: Bounds) -> tuple[str, ...]:
    """Только положительное вложение в собственные оси, без расширения области."""
    candidates = [
        p
        for p in plans
        if p.kind == "horizontal"
        and p.pdf_sha256 == vertical.pdf_sha256
        and p.elevation_mm == vertical.elevation_mm
    ]
    peers = [
        p
        for p in plans
        if p.kind == "vertical"
        and p.pdf_sha256 == vertical.pdf_sha256
        and p.elevation_mm == vertical.elevation_mm
    ]
    if peers != [vertical] or len(candidates) != 1 or compare(candidates[0], vertical):
        return ()
    return tuple(s.label for s in vertical.sections if inside(bounds, limits(vertical, s)))
