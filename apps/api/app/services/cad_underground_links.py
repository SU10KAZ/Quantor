"""Связи листов подземной части: линия стыка и общая система координат (ADR-0073).

Человек отмечает на двух листах одни и те же две точки объекта. По ним сервер знает, где кончается
счёт на каждом листе, и может сравнить участки, проведённые на разных листах. Масштаб по этим точкам
не определяется: он только проверяется по калибровкам обоих листов.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Final

from app.contracts.cad_underground import CadUndergroundJoint, JointSide, NormLine
from app.services.cad_underground_geometry import (
    Cut,
    Motion,
    Point,
    cross,
    motion_between,
)
from app.services.cad_underground_measure import SheetKey, SheetScale
from app.services.cad_underground_tracks import Slack, Span, no_slack

# Насколько могут разойтись длины одного отрезка на двух листах: ошибка клика и калибровки.
JOINT_TOLERANCE: Final = 0.01
# Точки ближе - поворот листа по ним неточен, и вдали от стыка листы разойдутся.
JOINT_MIN_MM: Final = 10_000.0
# Насколько человек промахивается, отмечая одну и ту же точку на двух листах.
CLICK_MM: Final = 300.0
# Косинус поворота, с которого второй лист считается перевёрнутым: точки названы наоборот.
TURNED_COS: Final = -0.7


def _key(side: JointSide) -> SheetKey:
    return side.revision_id, side.page_index


def _sign(value: float) -> int:
    return 1 if value > 0 else -1


@dataclass(slots=True)
class SheetLinks:
    """Стыки листов: где резать и как перевести точки листа в общую систему."""

    cuts: dict[SheetKey, list[Cut]] = field(default_factory=dict)
    # Лист - номер связанной группы и перевод его мм в систему группы.
    frames: dict[SheetKey, tuple[int, Motion]] = field(default_factory=dict)
    separate: set[frozenset[int]] = field(default_factory=set)
    # Стыки от корня группы до листа: по ним копится расхождение.
    paths: dict[SheetKey, frozenset[int]] = field(default_factory=dict)
    # Стык - его середина в системе группы и расхождение листов на миллиметр удаления от неё.
    drifts: dict[int, tuple[complex, float]] = field(default_factory=dict)
    # Стыки, которые не сошлись или у листа которых нет масштаба; точки слишком близко; наоборот.
    broken: int = 0
    short: int = 0
    turned: int = 0

    def group(self, sheet: SheetKey) -> int:
        return self.frames[sheet][0]

    def known(self, first: SheetKey, second: SheetKey) -> bool:
        """Отношение листов известно: общая система или «на листах разные места»."""
        groups = frozenset((self.group(first), self.group(second)))
        return len(groups) == 1 or groups in self.separate

    def slack(self, first: SheetKey, second: SheetKey) -> Slack:
        """Насколько листы могут разойтись в точке: по стыкам, которые лежат между ними."""
        between = [self.drifts[number] for number in self.paths[first] ^ self.paths[second]]
        if not between:
            return no_slack
        return lambda point: sum(rate * abs(point - centre) for centre, rate in between)

    def placed(self, sheet: SheetKey, spans: Sequence[Span]) -> list[Span]:
        move = self.frames[sheet][1]
        return [Span(span.start, span.end, move(span.a), move(span.b)) for span in spans]

    def ring(self, sheet: SheetKey, ring: Sequence[Point]) -> list[Point]:
        move = self.frames[sheet][1]
        moved = [move(complex(*point)) for point in ring]
        return [(point.real, point.imag) for point in moved]


def _cuts(joint: CadUndergroundJoint, first: NormLine, second: NormLine) -> tuple[Cut, Cut] | None:
    if joint.keep is None:
        return None
    turned = cross(first[0], first[1], joint.keep)
    if turned == 0:
        return None
    # Лист не зеркалят: на соседнем листе остаётся другая сторона той же линии.
    return Cut(*first, _sign(turned)), Cut(*second, -_sign(turned))


@dataclass(frozen=True, slots=True)
class _Step:
    """Второй лист в систему первого; `rate` - расхождение на миллиметр удаления от стыка."""

    motion: Motion
    centre: complex
    rate: float


def _step(
    first: NormLine, second: NormLine, a: SheetScale, b: SheetScale, links: SheetLinks
) -> _Step | None:
    target = (complex(*a.mm(first[0])), complex(*a.mm(first[1])))
    source = (complex(*b.mm(second[0])), complex(*b.mm(second[1])))
    lengths = abs(target[1] - target[0]), abs(source[1] - source[0])
    if min(lengths) < JOINT_MIN_MM:
        links.short += 1
        return None
    mismatch = abs(lengths[0] - lengths[1]) / max(lengths)
    if mismatch > JOINT_TOLERANCE:
        links.broken += 1
        return None
    motion = motion_between(source, target)
    if motion.turn.real < TURNED_COS:
        links.turned += 1
    return _Step(motion, (target[0] + target[1]) / 2, mismatch + CLICK_MM / min(lengths))


def link_sheets(
    joints: Sequence[CadUndergroundJoint],
    scales: Mapping[SheetKey, SheetScale | None],
    sheets: Sequence[SheetKey],
) -> SheetLinks:
    links = SheetLinks()
    order = dict.fromkeys(
        [*sheets, *(_key(side) for joint in joints for side in (joint.first, joint.second))]
    )
    neighbours: dict[SheetKey, list[tuple[SheetKey, Motion, int]]] = {key: [] for key in order}
    steps: dict[int, tuple[SheetKey, _Step]] = {}
    for number, joint in enumerate(joints):
        first, second = joint.first.line, joint.second.line
        if first is None or second is None:
            continue
        a, b = _key(joint.first), _key(joint.second)
        pair = _cuts(joint, first, second)
        if pair is not None:
            links.cuts.setdefault(a, []).append(pair[0])
            links.cuts.setdefault(b, []).append(pair[1])
        scale_a, scale_b = scales.get(a), scales.get(b)
        if scale_a is None or scale_b is None:
            links.broken += 1
            continue
        step = _step(first, second, scale_a, scale_b, links)
        if step is None:
            continue
        steps[number] = (a, step)
        neighbours[a].append((b, step.motion, number))
        neighbours[b].append((a, step.motion.inverse(), number))
    for number, root in enumerate(order):
        if root in links.frames:
            continue
        links.frames[root] = (number, Motion())
        links.paths[root] = frozenset()
        queue = [root]
        while queue:
            sheet = queue.pop()
            for other, motion, by in neighbours[sheet]:
                if other not in links.frames:
                    links.frames[other] = (number, links.frames[sheet][1].after(motion))
                    links.paths[other] = links.paths[sheet] | {by}
                    queue.append(other)
    for by, (sheet, found) in steps.items():
        links.drifts[by] = (links.frames[sheet][1](found.centre), found.rate)
    for joint in joints:
        if joint.mode == "separate":
            pair_of = frozenset((links.group(_key(joint.first)), links.group(_key(joint.second))))
            if len(pair_of) == 2:
                links.separate.add(pair_of)
    return links


def cut_lines(cuts: Sequence[Cut], scale: SheetScale) -> list[tuple[complex, complex]]:
    """Линии стыка листа в мм."""
    return [(complex(*scale.mm(cut.a)), complex(*scale.mm(cut.b))) for cut in cuts]


def along_line(span: Span, line: tuple[complex, complex], aside_mm: float) -> bool:
    """Кусок контура лежит вдоль линии стыка: стены и края там нет."""
    direction = (line[1] - line[0]) / abs(line[1] - line[0])
    ends = [((point - line[0]) * direction.conjugate()).imag for point in (span.a, span.b)]
    return all(math.fabs(value) <= aside_mm for value in ends)
