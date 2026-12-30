"""Выбор отметок элемента: детерминированный или внешней командой.

Любой ответ проходит `validate_decision`; сомнительный ответ - это `error`, а не догадка.
"""

import json
import math
import subprocess
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass
from itertools import chain
from typing import Final, Protocol, get_args

from .contracts import (
    ElementCandidate,
    EvidenceRef,
    ResolutionDecision,
    ResolutionStatus,
)

_STATUSES: Final[dict[str, ResolutionStatus]] = {
    status: status for status in get_args(ResolutionStatus)
}
_REQUIRED_KEYS: Final = frozenset(
    {"element_key", "status", "chosen_candidate_id", "evidence_ids", "reason"}
)
_ALLOWED_KEYS: Final = _REQUIRED_KEYS | {"alternatives"}


class ResolverAdapter(Protocol):
    """Подключаемый способ выбрать отметки элемента."""

    def resolve(
        self,
        element: ElementCandidate,
        evidences: Mapping[str, EvidenceRef],
        all_mark_counts: Mapping[str, int],
    ) -> ResolutionDecision: ...


def normalize_mark(mark: str | None) -> str:
    """Привести марку к виду для сравнения; пустая строка - марки нет."""
    return (mark or "").strip().upper()


def merge_ids(*groups: Iterable[str]) -> tuple[str, ...]:
    """Объединить ID без повторов с сохранением порядка."""
    return tuple(dict.fromkeys(chain.from_iterable(groups)))


def _error_decision(
    element: ElementCandidate,
    evidences: Mapping[str, EvidenceRef],
    reason: str,
) -> ResolutionDecision:
    known = tuple(item for item in element.evidence_ids if item in evidences)
    return ResolutionDecision(element.element_key, "error", None, known, reason)


def validate_decision(
    decision: ResolutionDecision,
    element: ElementCandidate,
    evidences: Mapping[str, EvidenceRef],
) -> ResolutionDecision:
    """Пропустить решение, только если все его ссылки существуют."""
    if decision.element_key != element.element_key:
        return _error_decision(element, evidences, "решение для другого элемента")

    cited = decision.evidence_ids
    if decision.status == "resolved":
        chosen_id = decision.chosen_candidate_id
        chosen = [c for c in element.elevation_candidates if c.id == chosen_id]
        if len(chosen) != 1:
            reason = f"кандидат {chosen_id!r} отсутствует или не единственный"
            return _error_decision(element, evidences, reason)
        if not decision.evidence_ids or not chosen[0].evidence_ids:
            reason = f"выбор {chosen_id!r} не подтверждён источниками"
            return _error_decision(element, evidences, reason)
        cited = merge_ids(cited, element.evidence_ids, chosen[0].evidence_ids)

    unknown = [item for item in cited if item not in evidences]
    if unknown:
        reason = f"неизвестные источники: {', '.join(unknown)}"
        return _error_decision(element, evidences, reason)
    return decision


class DeterministicResolver:
    """Выбор строго по совпадению марки, без приближений и предпочтений."""

    def resolve(
        self,
        element: ElementCandidate,
        evidences: Mapping[str, EvidenceRef],
        all_mark_counts: Mapping[str, int],
    ) -> ResolutionDecision:
        decision = self._decide(element, all_mark_counts)
        return validate_decision(decision, element, evidences)

    @staticmethod
    def _decide(
        element: ElementCandidate, all_mark_counts: Mapping[str, int]
    ) -> ResolutionDecision:
        key = element.element_key
        own = element.evidence_ids
        mark = normalize_mark(element.mark)
        if not mark:
            return ResolutionDecision(key, "missing", None, own, "у элемента нет марки")

        count = all_mark_counts.get(element.mark, 0)
        if count > 1:
            reason = f"марка {mark} встречается на плане {count} раз"
            return ResolutionDecision(key, "conflict", None, own, reason)

        matches = [
            candidate
            for candidate in element.elevation_candidates
            if normalize_mark(candidate.mark) == mark
        ]
        if not matches:
            reason = f"нет отметок с маркой {mark}"
            return ResolutionDecision(key, "missing", None, own, reason)

        cited = merge_ids(own, *(candidate.evidence_ids for candidate in matches))
        if len(matches) > 1:
            return ResolutionDecision(
                element_key=key,
                status="ambiguous",
                chosen_candidate_id=None,
                evidence_ids=cited,
                reason=f"марке {mark} подходят несколько отметок: {len(matches)}",
                alternatives=tuple(candidate.id for candidate in matches),
            )
        reason = f"единственное совпадение по марке {mark}"
        return ResolutionDecision(key, "resolved", matches[0].id, cited, reason)


def _string_tuple(name: str, value: object) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ValueError(f"{name}: ожидается список строк")
    return tuple(value)


def _parse_response(raw: str) -> ResolutionDecision:
    data = json.loads(raw)
    if not isinstance(data, dict):
        raise TypeError("ожидается объект JSON")
    if not _REQUIRED_KEYS <= set(data) <= _ALLOWED_KEYS:
        raise ValueError("набор полей не соответствует схеме")

    raw_status = data["status"]
    status = _STATUSES.get(raw_status) if isinstance(raw_status, str) else None
    if status is None:
        raise ValueError("status: недопустимое значение")
    chosen = data["chosen_candidate_id"]
    if chosen is not None and not isinstance(chosen, str):
        raise ValueError("chosen_candidate_id: ожидается строка или null")
    for name in ("element_key", "reason"):
        if not isinstance(data[name], str) or not data[name].strip():
            raise ValueError(f"{name}: ожидается непустая строка")

    return ResolutionDecision(
        element_key=data["element_key"],
        status=status,
        chosen_candidate_id=chosen,
        evidence_ids=_string_tuple("evidence_ids", data["evidence_ids"]),
        reason=data["reason"],
        alternatives=_string_tuple("alternatives", data.get("alternatives", [])),
    )


@dataclass(frozen=True, slots=True)
class CliResolverAdapter:
    """Резолвер во внешнем процессе: JSON в stdin, JSON из stdout.

    Запрос: `element`, `elevation_candidates`, `evidences`, `all_mark_counts`.
    Ответ: поля `ResolutionDecision`, необязательно только `alternatives` (ID кандидатов).
    Любой сбой возвращается как `error`; к другому резолверу адаптер не переходит.
    """

    command: tuple[str, ...]
    timeout_s: float = 60.0

    def __post_init__(self) -> None:
        if not self.command:
            raise ValueError("command: команда не задана")
        if not math.isfinite(self.timeout_s) or self.timeout_s <= 0:
            raise ValueError("timeout_s должен быть положительным конечным числом")

    def resolve(
        self,
        element: ElementCandidate,
        evidences: Mapping[str, EvidenceRef],
        all_mark_counts: Mapping[str, int],
    ) -> ResolutionDecision:
        candidates = element.elevation_candidates
        relevant_ids = merge_ids(
            element.evidence_ids,
            element.plan_polygon_mm.evidence_ids,
            *(candidate.evidence_ids for candidate in candidates),
        )
        # Проверка ответа идёт по этому же набору: чужой источник - тоже ошибка.
        relevant = {item: evidences[item] for item in relevant_ids if item in evidences}

        element_payload = asdict(element)
        candidates_payload = element_payload.pop("elevation_candidates")
        request = json.dumps(
            {
                "element": element_payload,
                "elevation_candidates": candidates_payload,
                "evidences": [asdict(evidence) for evidence in relevant.values()],
                "all_mark_counts": dict(all_mark_counts),
            },
            allow_nan=False,
        )

        try:
            completed = subprocess.run(
                self.command,
                input=request,
                text=True,
                encoding="utf-8",
                capture_output=True,
                timeout=self.timeout_s,
                check=False,
            )
        except subprocess.TimeoutExpired:
            reason = f"резолвер не ответил за {self.timeout_s:g} с"
            return _error_decision(element, relevant, reason)
        except (OSError, ValueError) as exc:
            # ValueError - ответ не в UTF-8 или недопустимые аргументы команды.
            reason = f"резолвер не выполнен: {type(exc).__name__}"
            return _error_decision(element, relevant, reason)
        if completed.returncode != 0:
            reason = f"резолвер завершился с кодом {completed.returncode}"
            return _error_decision(element, relevant, reason)

        try:
            decision = _parse_response(completed.stdout)
        except json.JSONDecodeError:
            return _error_decision(element, relevant, "ответ резолвера - не JSON")
        except (ValueError, TypeError, RecursionError) as exc:
            reason = f"ответ резолвера нарушает схему: {exc}"
            return _error_decision(element, relevant, reason)

        known_ids = {candidate.id for candidate in candidates}
        if not known_ids.issuperset(decision.alternatives):
            reason = "в alternatives указан неизвестный кандидат"
            return _error_decision(element, relevant, reason)
        return validate_decision(decision, element, relevant)
