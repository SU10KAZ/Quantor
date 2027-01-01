"""Выбор отметок элемента: детерминированный или внешней командой.

Любой ответ проходит `validate_decision`; сомнительный ответ - это `error`, а не догадка.
"""

import json
import math
import subprocess
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, replace
from itertools import chain
from typing import Final, Literal, Protocol, get_args

from .contracts import (
    AssumptionRef,
    ElementCandidate,
    ElevationCandidate,
    EvidenceRef,
    ResolutionDecision,
    ResolutionSource,
    ResolutionStatus,
)

# Ссылка размером с лист вместо настоящего места: только для ручного разбора.
WHOLE_SHEET_FALLBACK_KIND: Final = "whole_sheet_fallback"
# Замечание контекста - тоже запись размером с лист, а не доказательство.
_DIAGNOSTIC_KINDS: Final = frozenset({WHOLE_SHEET_FALLBACK_KIND, "context_issue"})

_STATUSES: Final[dict[str, ResolutionStatus]] = {
    status: status for status in get_args(ResolutionStatus)
}
_SOURCES: Final[dict[str, ResolutionSource]] = {
    source: source for source in get_args(ResolutionSource)
}
_REQUIRED_KEYS: Final = frozenset(
    {"element_key", "status", "chosen_candidate_id", "evidence_ids", "reason"}
)
_ALLOWED_KEYS: Final = _REQUIRED_KEYS | {
    "alternatives",
    "resolution_source",
    "assumptions",
    "rule_package_sha256",
}
_ASSUMPTION_REQUIRED_KEYS: Final = frozenset(
    {
        "id",
        "skill_id",
        "skill_version",
        "package_sha256",
        "rule_id",
        "rationale",
        "alternatives",
        "question_for_engineer",
    }
)
_ASSUMPTION_ALLOWED_KEYS: Final = _ASSUMPTION_REQUIRED_KEYS | {"volume_impact_note"}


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


def _package_refusal(
    decision: ResolutionDecision,
    assumptions: Sequence[AssumptionRef],
    approved_packages: Mapping[str, str] | None,
) -> str | None:
    """Причина отказа, если пакет допущения не утверждён или назван другой пакет."""
    for item in assumptions:
        if (
            approved_packages is not None
            and approved_packages.get(item.skill_id) != item.package_sha256
        ):
            return f"пакет скилла {item.skill_id!r} не утверждён или изменён"
        if decision.rule_package_sha256 not in (None, item.package_sha256):
            return f"rule_package_sha256 не совпадает с пакетом допущения {item.id!r}"
    return None


def _assumption_refusal(
    decision: ResolutionDecision,
    chosen: ElevationCandidate,
    assumptions: Sequence[AssumptionRef],
) -> str | None:
    """Причина отказа, если выбор скрывает допущение или не может его назвать."""
    if not set(chosen.assumptions) <= set(decision.assumptions):
        return (
            "выбранный кандидат опирается на допущение, "
            "но assumptions пуст или передан не полностью"
        )
    if not assumptions:
        return "resolution_source='skill_assumption' без единого допущения"
    if decision.resolution_source != "skill_assumption":
        return "решение с допущением должно иметь resolution_source='skill_assumption'"
    return None


def validate_decision(
    decision: ResolutionDecision,
    element: ElementCandidate,
    evidences: Mapping[str, EvidenceRef],
    *,
    approved_packages: Mapping[str, str] | None = None,
    has_current_stage_p_fact: bool = False,
    decision_origin: Literal["deterministic", "ai", "skill"] = "deterministic",
) -> ResolutionDecision:
    """Пропустить решение, только если его источники и происхождение честные.

    `approved_packages` - утверждённые пакеты, `skill_id -> sha256`. При `None` пакет
    не сверяется; пустой словарь отклоняет любое допущение.
    """
    if decision.element_key != element.element_key:
        return _error_decision(element, evidences, "решение для другого элемента")

    cited = decision.evidence_ids
    chosen: ElevationCandidate | None = None
    if decision.status == "resolved":
        chosen_id = decision.chosen_candidate_id
        matches = [c for c in element.elevation_candidates if c.id == chosen_id]
        if len(matches) != 1:
            reason = f"кандидат {chosen_id!r} отсутствует или не единственный"
            return _error_decision(element, evidences, reason)
        chosen = matches[0]
        if not decision.evidence_ids or not chosen.evidence_ids:
            reason = f"выбор {chosen_id!r} не подтверждён источниками"
            return _error_decision(element, evidences, reason)
        cited = merge_ids(cited, element.evidence_ids, chosen.evidence_ids)

    unknown = [item for item in cited if item not in evidences]
    if unknown:
        reason = f"неизвестные источники: {', '.join(unknown)}"
        return _error_decision(element, evidences, reason)
    if chosen and any(evidences[item].kind in _DIAGNOSTIC_KINDS for item in cited):
        reason = "фоллбэк на весь лист не является доказательством решения"
        return _error_decision(element, evidences, reason)

    # Без этого решение ИИ унаследовало бы от элемента пометку «подтвердил человек».
    if decision_origin != "deterministic" and (
        decision.resolution_source == "confirmed"
        or (chosen and element.resolution_source == "confirmed")
    ):
        reason = "ИИ и скилл не имеют права выставлять resolution_source='confirmed'"
        return _error_decision(element, evidences, reason)

    chosen_assumptions = chosen.assumptions if chosen else ()
    assumptions = tuple(dict.fromkeys((*decision.assumptions, *chosen_assumptions)))
    if assumptions or decision.resolution_source == "skill_assumption":
        refusal = _package_refusal(decision, assumptions, approved_packages)
        if refusal:
            return _error_decision(element, evidences, refusal)
        if has_current_stage_p_fact:
            return ResolutionDecision(
                element_key=element.element_key,
                status="conflict",
                chosen_candidate_id=None,
                evidence_ids=cited,
                reason="допущение скилла запрещено при наличии факта текущей стадии П",
            )
        if chosen:
            refusal = _assumption_refusal(decision, chosen, assumptions)
            if refusal:
                return _error_decision(element, evidences, refusal)

    if chosen and decision_origin == "ai" and decision.resolution_source is None:
        decision = replace(decision, resolution_source="ai_resolved")
    if chosen and decision_origin != "deterministic":
        source = "ai_resolved" if decision_origin == "ai" else "rule_derived"
        if decision.resolution_source not in (source, "skill_assumption"):
            reason = f"недопустимый resolution_source для {decision_origin}"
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


def _string(name: str, value: object) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{name}: ожидается строка")
    return value


def _optional_string(name: str, value: object) -> str | None:
    return None if value is None else _string(name, value)


def _parse_source(value: object) -> ResolutionSource | None:
    if value is None:
        return None
    source = _SOURCES.get(_string("resolution_source", value))
    # Подтверждает только человек, внешний процесс этого сделать не может.
    if source is None or source == "confirmed":
        raise ValueError("resolution_source: недопустимое значение")
    return source


def _parse_assumptions(value: object) -> tuple[AssumptionRef, ...]:
    if not isinstance(value, list):
        raise TypeError("assumptions: ожидается список")
    result: list[AssumptionRef] = []
    for item in value:
        keys: set[str] = set(item) if isinstance(item, dict) else set()
        if not _ASSUMPTION_REQUIRED_KEYS <= keys <= _ASSUMPTION_ALLOWED_KEYS:
            raise ValueError("assumptions: набор полей не соответствует схеме")
        result.append(
            AssumptionRef(
                id=_string("id", item["id"]),
                skill_id=_string("skill_id", item["skill_id"]),
                skill_version=_string("skill_version", item["skill_version"]),
                package_sha256=_string("package_sha256", item["package_sha256"]),
                rule_id=_string("rule_id", item["rule_id"]),
                rationale=_string("rationale", item["rationale"]),
                alternatives=_string_tuple("alternatives", item["alternatives"]),
                question_for_engineer=_string(
                    "question_for_engineer", item["question_for_engineer"]
                ),
                volume_impact_note=_optional_string(
                    "volume_impact_note", item.get("volume_impact_note")
                ),
            )
        )
    return tuple(result)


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
        resolution_source=_parse_source(data.get("resolution_source")),
        assumptions=_parse_assumptions(data.get("assumptions", [])),
        rule_package_sha256=_optional_string(
            "rule_package_sha256", data.get("rule_package_sha256")
        ),
    )


@dataclass(frozen=True, slots=True)
class CliResolverAdapter:
    """Резолвер во внешнем процессе: JSON в stdin, JSON из stdout.

    Запрос: `element`, `elevation_candidates`, `evidences`, `all_mark_counts`.
    Ответ: поля `ResolutionDecision`; необязательны `alternatives` (ID кандидатов),
    `resolution_source` (кроме `confirmed`), `assumptions` и `rule_package_sha256`.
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
