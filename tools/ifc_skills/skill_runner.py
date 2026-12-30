"""Предложения по кандидатам плит. Решения и модель здесь не создаются."""

from __future__ import annotations

import json
import math
from collections.abc import Iterable, Mapping
from dataclasses import asdict, dataclass, field
from hashlib import sha256
from pathlib import Path
from typing import Literal

from tools.ifc_core.context import (
    ContextCandidateBuilder,
    ContextProvider,
    ContextSheetExtractor,
    SheetContext,
    SlabRegionMask,
)

Source = Literal["rule_derived", "skill_assumption"]
_SIGNED_FIELDS = ("id", "version", "applicability", "rules", "provenance")


@dataclass(frozen=True, slots=True)
class SkillProposal:
    schema_version: int = field(default=1, kw_only=True)
    element_key: str
    skill_id: str
    skill_version: str
    package_sha256: str
    rule_id: str
    target_parameter: str
    proposed_value_mm: float | None
    source: Source
    alternatives: tuple[str, ...]
    question_for_engineer: str
    evidence_ids: tuple[str, ...]

    def __post_init__(self) -> None:
        if self.schema_version != 1 or self.source not in (
            "rule_derived",
            "skill_assumption",
        ):
            raise ValueError("Недопустимая версия или источник предложения")
        value = self.proposed_value_mm
        if value is not None and not math.isfinite(value):
            raise ValueError("Неконечное значение предложения")


@dataclass(frozen=True, slots=True)
class _Rule:
    rule_id: str
    kind: str
    target: str
    condition: str
    value: float | None
    source: Source
    alternatives: tuple[str, ...]
    question: str

    def matches(self, slab: SlabRegionMask) -> bool:
        if self.kind not in (slab.kind, "slab", "*"):
            return False
        if self.condition == "missing_top_mm":
            return self.target == "top_mm" and slab.top_mm is None
        if self.condition == "missing_thickness_mm":
            return self.target == "thickness_mm" and slab.thickness_mm is None
        if self.condition == "unconfirmed_base":
            return not slab.confirmed and self.target in (
                "top_mm",
                "bottom_mm",
                "thickness_mm",
            )
        return False


def _text(value: object, key: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Требуется непустая строка {key}")
    return value


def _rule(raw: Mapping[str, object], default_kind: str) -> _Rule:
    source = raw.get("produces_source")
    if source not in ("rule_derived", "skill_assumption"):
        raise ValueError("Недопустимый produces_source")
    value = raw.get(
        "proposed_value_mm", raw.get("value_mm", raw.get("default_value_mm"))
    )
    proposed: float | None = None
    if value is not None:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise TypeError("Некорректное значение proposed_value_mm")
        proposed = float(value)
        if not math.isfinite(proposed):
            raise ValueError("Неконечное значение proposed_value_mm")
    alternatives = raw.get("alternatives", ())
    if not isinstance(alternatives, (list, tuple)):
        raise TypeError("Ожидается список alternatives")
    question = raw.get("question_for_engineer", raw.get("question_template", ""))
    if not isinstance(question, str):
        raise TypeError("Ожидается строка question_for_engineer")
    return _Rule(
        rule_id=_text(raw.get("rule_id", raw.get("id")), "rule_id"),
        kind=_text(raw.get("element_kind", default_kind), "element_kind"),
        target=_text(raw.get("target_parameter"), "target_parameter"),
        condition=_text(raw.get("condition"), "condition"),
        value=proposed,
        source="rule_derived" if source == "rule_derived" else "skill_assumption",
        alternatives=tuple(_text(item, "alternatives") for item in alternatives),
        question=question,
    )


@dataclass(frozen=True, slots=True)
class _Package:
    skill_id: str
    version: str
    digest: str
    kinds: tuple[str, ...]
    rules: tuple[_Rule, ...]


def _load_package(manifest_dict: Mapping[str, object] | Path | str) -> _Package:
    if isinstance(manifest_dict, (Path, str)):
        raw = json.loads(Path(manifest_dict).read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            raise TypeError("Ожидается объект manifest.json")
        manifest_dict = raw
    if manifest_dict.get("status") == "DEPRECATED":
        raise ValueError("Пакет DEPRECATED")
    if manifest_dict.get("produces_source") == "confirmed":
        raise ValueError("Недопустимый produces_source")
    if not all(key in manifest_dict for key in _SIGNED_FIELDS):
        raise ValueError("Неполный manifest.json")
    content = {key: manifest_dict[key] for key in _SIGNED_FIELDS}
    canonical = json.dumps(
        content,
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
        allow_nan=False,
    )
    digest = sha256(canonical.encode("utf-8")).hexdigest()
    if manifest_dict.get("sha256") != digest:
        raise ValueError("Не совпадает sha256 пакета")

    applicability = content["applicability"]
    if not isinstance(applicability, Mapping):
        raise TypeError("Ожидается объект applicability")
    kinds = applicability.get("element_kinds", applicability.get("element_kind", "*"))
    if isinstance(kinds, str):
        kinds = (kinds,)
    if not isinstance(kinds, (list, tuple)):
        raise TypeError("Некорректный element_kind")
    allowed = tuple(_text(kind, "element_kind") for kind in kinds)
    default_kind = allowed[0] if len(allowed) == 1 else "*"

    rules = content["rules"]
    if not isinstance(rules, (list, tuple)):
        raise TypeError("Ожидается список rules")
    parsed: list[_Rule] = []
    for rule in rules:
        if not isinstance(rule, Mapping):
            raise TypeError("Ожидается объект правила")
        parsed.append(_rule(rule, default_kind))
    return _Package(
        _text(content["id"], "id"),
        _text(content["version"], "version"),
        digest,
        allowed,
        tuple(parsed),
    )


@dataclass(frozen=True, slots=True)
class _Snapshot:
    """Один и тот же набор листов для построителя и проверки условий."""

    contexts: tuple[SheetContext, ...]

    def load_contexts(self, revision_id: str) -> tuple[SheetContext, ...]:
        return self.contexts


def _order(row: SkillProposal) -> tuple[str, ...]:
    return (
        row.element_key,
        row.skill_id,
        row.skill_version,
        row.rule_id,
        row.target_parameter,
    )


def run_skill(
    manifest_dict: Mapping[str, object] | Path | str,
    provider: ContextProvider,
    revision_id: str,
    *,
    project_key: str | None = None,
    building_key: str = "B1",
) -> tuple[SkillProposal, ...]:
    package = _load_package(manifest_dict)
    snapshot = _Snapshot(provider.load_contexts(revision_id))
    sheets = ContextSheetExtractor(snapshot, revision_id).extract()
    builder = ContextCandidateBuilder(
        snapshot,
        revision_id,
        project_key=project_key or revision_id,
        building_key=building_key,
    )
    # Ключи с учётом повторных марок и резервные evidence_ids назначает ядро.
    items = builder.build_candidates(sheets)
    candidates = (item for item in items if item.kind != "context_issue")
    masks = (
        slab for ctx in snapshot.contexts for view in ctx.views for slab in view.slabs
    )
    proposals: list[SkillProposal] = []
    for candidate, mask in zip(candidates, masks, strict=True):
        if not {"*", "slab", mask.kind}.intersection(package.kinds):
            continue
        for rule in package.rules:
            if rule.matches(mask):
                proposals.append(
                    SkillProposal(
                        element_key=candidate.element_key,
                        skill_id=package.skill_id,
                        skill_version=package.version,
                        package_sha256=package.digest,
                        rule_id=rule.rule_id,
                        target_parameter=rule.target,
                        proposed_value_mm=rule.value,
                        source=rule.source,
                        alternatives=rule.alternatives,
                        question_for_engineer=rule.question,
                        evidence_ids=candidate.evidence_ids,
                    )
                )
    return tuple(sorted(proposals, key=_order))


def write_proposals_jsonl(path: Path, proposals: Iterable[SkillProposal]) -> None:
    with path.open("w", encoding="utf-8", newline="\n") as stream:
        for proposal in sorted(proposals, key=_order):
            json.dump(
                asdict(proposal),
                stream,
                ensure_ascii=False,
                sort_keys=True,
                allow_nan=False,
            )
            stream.write("\n")


def read_proposals_jsonl(path: Path) -> tuple[SkillProposal, ...]:
    rows: list[SkillProposal] = []
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            raw = json.loads(line)
            raw["alternatives"] = tuple(raw["alternatives"])
            raw["evidence_ids"] = tuple(raw["evidence_ids"])
            rows.append(SkillProposal(**raw))
    return tuple(sorted(rows, key=_order))
