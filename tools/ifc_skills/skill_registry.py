"""Офлайн-реестр пакетов правил: контракт manifest.json, хэш и гейты приёмки."""

import hashlib
import json
import math
import os
import re
from collections.abc import Collection, Mapping, Sequence
from dataclasses import MISSING, Field, asdict, dataclass, fields, replace
from datetime import date, datetime, timedelta
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Final, Literal, NoReturn, cast, get_args

SCHEMA_VERSION: Final = 1

SkillStatus = Literal["DRAFT", "APPROVED", "DEPRECATED"]
# Правило не подтверждает данные само: "confirmed" ставит только человек.
RuleSource = Literal["rule_derived", "skill_assumption"]
Discipline = Literal["KR", "AR", "FACADE"]

MIN_BUREAU_PRECISION: Final = 0.95
MIN_ENGINEER_TIME_REDUCTION_PCT: Final = 25.0
MIN_ROOT_CAUSE_REDUCTION_PCT: Final = 30.0

_PROJECT_ID: Final = re.compile(r"P[0-9]{2,}")
_BUREAU_ID: Final = re.compile(r"B[0-9]{2,}")
_SHA256: Final = re.compile(r"[0-9a-f]{64}")
_SLUG: Final = re.compile(r"[a-z0-9][a-z0-9_-]*")
_SEMVER: Final = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+")

# Статус и слепая проверка в хэш не входят: приёмка не меняет сами правила.
_HASHED_FIELDS: Final = ("id", "version", "applicability", "rules", "provenance")

# Границы слова, для которых подчёркивание — разделитель, а не буква.
_START: Final = r"(?<![^\W_])"
_END: Final = r"(?![^\W_])"

# Только структурные признаки: настоящие имена проектов в git не попадают.
_LEAK_PATTERNS: Final = (
    (
        "абсолютный путь домашнего каталога",
        re.compile(r"[\\/](?:users|home)[\\/]", re.IGNORECASE),
    ),
    (
        "абсолютный путь диска Windows",
        re.compile(_START + r"[a-z]:[\\/]", re.IGNORECASE),
    ),
    (
        "каталог частных комплектов стадии П",
        re.compile(_START + r"test(?:[\s-]|%20)+pd" + _END, re.IGNORECASE),
    ),
    (
        "каталог частных пар П и РД",
        re.compile(_START + r"test[\\/]+p[\\/]+rd" + _END, re.IGNORECASE),
    ),
    (
        "приватный каталог",
        re.compile(_START + r"private[\\/]", re.IGNORECASE),
    ),
)


def _require_text(name: str, *values: str) -> None:
    if not all(value.strip() for value in values):
        raise ValueError(f"{name}: пустая строка недопустима")


def _require_finite(name: str, *values: float) -> None:
    if not all(math.isfinite(value) for value in values):
        raise ValueError(f"{name}: число должно быть конечным")


def _require_match(name: str, pattern: re.Pattern[str], value: str) -> None:
    if not pattern.fullmatch(value):
        raise ValueError(f"{name}: недопустимый формат")


def _require_choice(name: str, value: str, allowed: tuple[str, ...]) -> None:
    if value not in allowed:
        raise ValueError(f"{name}: допустимо только {', '.join(allowed)}")


def _require_ids(name: str, pattern: re.Pattern[str], ids: Collection[str]) -> None:
    # Само значение не печатается: это может быть настоящее имя проекта.
    if not all(pattern.fullmatch(value) for value in ids):
        raise ValueError(f"{name}: требуются обезличенные ID")
    if len(set(ids)) != len(ids):
        raise ValueError(f"{name}: ID повторяются")


def _require_shares(name: str, shares: Mapping[str, float]) -> None:
    _require_ids(name, _BUREAU_ID, shares)
    if not all(0.0 <= value <= 1.0 for value in shares.values()):
        raise ValueError(f"{name}: доля должна быть от 0 до 1")


def _require_utc(name: str, value: str) -> None:
    """Принять дату ISO-8601 либо момент времени строго в UTC."""
    try:
        date.fromisoformat(value)
        return
    except ValueError:
        pass
    try:
        moment = datetime.fromisoformat(value)
    except ValueError:
        raise ValueError(f"{name}: ожидается дата или время ISO-8601") from None
    if moment.utcoffset() != timedelta(0):
        raise ValueError(f"{name}: время должно быть в UTC")


@dataclass(frozen=True, slots=True)
class RuleSpec:
    """Одно детерминированное правило и вопрос инженеру на случай отказа."""

    rule_id: str
    element_kind: str
    target_parameter: str
    condition: str
    action: str
    produces_source: RuleSource
    question_template: str
    alternatives: tuple[str, ...] = ()
    default_value_mm: float | None = None

    def __post_init__(self) -> None:
        _require_text(
            "rule",
            self.rule_id,
            self.element_kind,
            self.target_parameter,
            self.condition,
            self.action,
            self.question_template,
        )
        _require_choice("produces_source", self.produces_source, get_args(RuleSource))
        if self.default_value_mm is not None:
            _require_finite("default_value_mm", self.default_value_mm)
            # 200 и 200.0 дают разный JSON: без приведения хэш зависел бы от записи.
            object.__setattr__(self, "default_value_mm", float(self.default_value_mm))


@dataclass(frozen=True, slots=True)
class SkillApplicability:
    """Где пакет правил применим."""

    disciplines: tuple[Discipline, ...]
    element_kinds: tuple[str, ...]
    predicates: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        for discipline in self.disciplines:
            _require_choice("disciplines", discipline, get_args(Discipline))


@dataclass(frozen=True, slots=True)
class SkillProvenance:
    """На каких обезличенных проектах и бюро выведены правила."""

    train_project_ids: tuple[str, ...]
    bureau_ids: tuple[str, ...]
    extracted_at: str

    def __post_init__(self) -> None:
        _require_ids("train_project_ids", _PROJECT_ID, self.train_project_ids)
        _require_ids("bureau_ids", _BUREAU_ID, self.bureau_ids)
        _require_utc("extracted_at", self.extracted_at)


@dataclass(frozen=True, slots=True)
class BlindEvalResult:
    """Итог слепой проверки на отложенных проектах."""

    holdout_project_ids: tuple[str, ...]
    pre_rd_baseline_sha256: str
    baseline_recorded_before_rd: bool
    false_positive_bodies: int
    unconfirmed_in_accepted: int
    per_bureau_precision: dict[str, float]
    refusal_rates: dict[str, float]
    engineer_time_reduction_pct: float
    review_root_cause_reduction_pct: float

    def __post_init__(self) -> None:
        _require_ids("holdout_project_ids", _PROJECT_ID, self.holdout_project_ids)
        _require_match("pre_rd_baseline_sha256", _SHA256, self.pre_rd_baseline_sha256)
        if self.false_positive_bodies < 0 or self.unconfirmed_in_accepted < 0:
            raise ValueError("blind_eval: счётчики не могут быть отрицательными")
        _require_shares("per_bureau_precision", self.per_bureau_precision)
        _require_shares("refusal_rates", self.refusal_rates)
        _require_finite(
            "blind_eval",
            self.engineer_time_reduction_pct,
            self.review_root_cause_reduction_pct,
        )


@dataclass(frozen=True, slots=True)
class SkillManifest:
    """Содержимое manifest.json; соответствие хэша проверяет validate_package."""

    schema_version: int
    id: str
    version: str
    sha256: str
    status: SkillStatus
    applicability: SkillApplicability
    rules: tuple[RuleSpec, ...]
    provenance: SkillProvenance
    blind_eval: BlindEvalResult | None = None

    def __post_init__(self) -> None:
        _require_match("id", _SLUG, self.id)
        _require_match("version", _SEMVER, self.version)
        _require_match("sha256", _SHA256, self.sha256)
        _require_choice("status", self.status, get_args(SkillStatus))


@dataclass(frozen=True, slots=True)
class SkillPackage:
    """Манифест и синтетические фикстуры пакета: пути или тексты."""

    manifest: SkillManifest
    fixtures: tuple[str, ...] = ()


def compute_manifest_sha256(manifest: SkillManifest) -> str:
    """Хэш правил, применимости и происхождения; от статуса не зависит."""
    data = asdict(manifest)
    raw = json.dumps(
        {name: data[name] for name in _HASHED_FIELDS},
        sort_keys=True,
        ensure_ascii=False,
        separators=(",", ":"),
        allow_nan=False,
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def validate_no_holdout_leak(
    texts: Sequence[str], *, holdout_ids: Sequence[str] = ()
) -> list[str]:
    """Найти частные пути и ID отложенных проектов; сам текст в причину не входит."""
    errors: list[str] = []
    patterns = list(_LEAK_PATTERNS)
    for holdout_id in sorted(set(holdout_ids)):
        if not holdout_id.strip():
            errors.append("holdout_ids: пустой идентификатор")
            continue
        pattern = re.compile(_START + re.escape(holdout_id) + _END, re.IGNORECASE)
        patterns.append(("ID отложенного проекта", pattern))
    for index, text in enumerate(texts):
        found = dict.fromkeys(label for label, regex in patterns if regex.search(text))
        errors.extend(f"[{index}]: {label}" for label in found)
    return errors


def _manifest_texts(manifest: SkillManifest) -> tuple[str, ...]:
    """Свободный текст манифеста; provenance и blind_eval законно содержат ID."""
    texts = [
        manifest.id,
        *manifest.applicability.element_kinds,
        *manifest.applicability.predicates,
    ]
    for rule in manifest.rules:
        texts += [
            rule.rule_id,
            rule.element_kind,
            rule.target_parameter,
            rule.condition,
            rule.action,
            rule.question_template,
            *rule.alternatives,
        ]
    return tuple(texts)


def _acceptance_errors(manifest: SkillManifest) -> list[str]:
    """Гейты, без которых пакет не может быть APPROVED."""
    result = manifest.blind_eval
    if result is None:
        return ["blind_eval: нет слепой проверки"]
    errors: list[str] = []
    if not manifest.rules:
        errors.append("rules: в пакете нет правил")
    if result.baseline_recorded_before_rd is not True:
        errors.append("baseline_recorded_before_rd: прогноз не записан до открытия РД")
    if not result.holdout_project_ids:
        errors.append("holdout_project_ids: нужен хотя бы один отложенный проект")
    if result.false_positive_bodies != 0:
        errors.append("false_positive_bodies: есть лишние тела")
    if result.unconfirmed_in_accepted != 0:
        errors.append("unconfirmed_in_accepted: неподтверждённое попало в принятое")
    if not result.per_bureau_precision:
        errors.append("per_bureau_precision: нет точности по бюро")
    for bureau, precision in sorted(result.per_bureau_precision.items()):
        if precision < MIN_BUREAU_PRECISION:
            errors.append(f"per_bureau_precision[{bureau}]: ниже порога")
        if bureau not in result.refusal_rates:
            errors.append(f"refusal_rates[{bureau}]: нет доли отказов")
    if result.engineer_time_reduction_pct < MIN_ENGINEER_TIME_REDUCTION_PCT:
        errors.append("engineer_time_reduction_pct: ниже порога")
    if result.review_root_cause_reduction_pct < MIN_ROOT_CAUSE_REDUCTION_PCT:
        errors.append("review_root_cause_reduction_pct: ниже порога")
    return errors


def validate_package(
    package: SkillPackage, *, holdout_ids: Sequence[str] = ()
) -> list[str]:
    """Вернуть все нарушения пакета; пустой список — пакет годен для своего статуса."""
    manifest = package.manifest
    errors: list[str] = []
    if manifest.schema_version != SCHEMA_VERSION:
        errors.append("schema_version: версия схемы не поддерживается")
    if manifest.sha256 != compute_manifest_sha256(manifest):
        errors.append("sha256: не совпадает с содержимым манифеста")
    rule_ids = {rule.rule_id for rule in manifest.rules}
    if len(rule_ids) != len(manifest.rules):
        errors.append("rules: rule_id повторяются")

    holdout = set(holdout_ids)
    if manifest.blind_eval is not None:
        holdout.update(manifest.blind_eval.holdout_project_ids)
    if holdout.intersection(manifest.provenance.train_project_ids):
        errors.append("train_project_ids: пересекаются с отложенными проектами")
    leak_ids = sorted(holdout)
    for name, texts in (
        ("fixtures", package.fixtures),
        ("manifest", _manifest_texts(manifest)),
    ):
        leaks = validate_no_holdout_leak(texts, holdout_ids=leak_ids)
        errors.extend(f"{name}: {leak}" for leak in leaks)

    if manifest.status == "APPROVED":
        errors.extend(_acceptance_errors(manifest))
    return errors


def promote_to_approved(
    package: SkillPackage, blind_eval: BlindEvalResult
) -> SkillPackage:
    """Перевести DRAFT в APPROVED, если выполнены все гейты; иначе ValueError."""
    if package.manifest.status != "DRAFT":
        raise ValueError("status: утвердить можно только DRAFT")
    manifest = replace(package.manifest, status="APPROVED", blind_eval=blind_eval)
    approved = replace(package, manifest=manifest)
    errors = validate_package(approved)
    if errors:
        raise ValueError("; ".join(errors))
    return approved


def _object(
    value: object, name: str, contract: tuple[Field[object], ...]
) -> dict[str, object]:
    """Проверить, что ключи объекта JSON точно соответствуют полям контракта."""
    if not isinstance(value, Mapping):
        raise TypeError(f"{name}: ожидается объект JSON")
    known = {item.name for item in contract}
    required = {
        item.name
        for item in contract
        if item.default is MISSING and item.default_factory is MISSING
    }
    if not known.issuperset(value):
        raise ValueError(f"{name}: неизвестные поля")
    missing = sorted(required.difference(value))
    if missing:
        raise ValueError(f"{name}: нет полей {', '.join(missing)}")
    return dict(value)


def _string(value: object, name: str) -> str:
    if not isinstance(value, str):
        raise TypeError(f"{name}: ожидается строка")
    return value


def _strings(value: object, name: str) -> tuple[str, ...]:
    if not isinstance(value, list | tuple):
        raise TypeError(f"{name}: ожидается список")
    return tuple(_string(item, name) for item in value)


def _boolean(value: object, name: str) -> bool:
    if not isinstance(value, bool):
        raise TypeError(f"{name}: ожидается true или false")
    return value


def _integer(value: object, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name}: ожидается целое число")
    return value


def _number(value: object, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise TypeError(f"{name}: ожидается число")
    try:
        number = float(value)
    except OverflowError:
        raise ValueError(f"{name}: число слишком велико") from None
    _require_finite(name, number)
    return number


def _numbers(value: object, name: str) -> dict[str, float]:
    if not isinstance(value, Mapping):
        raise TypeError(f"{name}: ожидается объект JSON")
    return {_string(key, name): _number(item, name) for key, item in value.items()}


def _unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError("JSON: ключ повторяется")
    return data


def _reject_constant(_name: str) -> NoReturn:
    raise ValueError("JSON: NaN и Infinity недопустимы")


def _load_object(text: str) -> dict[str, object]:
    """Прочитать объект JSON без повторных ключей и нечисловых констант."""
    data: object = json.loads(
        text, object_pairs_hook=_unique, parse_constant=_reject_constant
    )
    if not isinstance(data, dict):
        raise TypeError("JSON: ожидается объект")
    return data


def _write_text(path: Path, text: str) -> None:
    """Заменить файл только после успешной записи временного рядом с ним."""
    data = text.encode("utf-8")
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(
        dir=path.parent, prefix=f".{path.name}.", suffix=".tmp", delete_on_close=False
    ) as temporary:
        temporary.write(data)
        temporary.close()
        os.replace(temporary.name, path)


def _rule(value: object) -> RuleSpec:
    data = _object(value, "rules", fields(RuleSpec))
    raw = data.get("default_value_mm")
    default = None if raw is None else _number(raw, "default_value_mm")
    source = _string(data["produces_source"], "produces_source")
    return RuleSpec(
        rule_id=_string(data["rule_id"], "rule_id"),
        element_kind=_string(data["element_kind"], "element_kind"),
        target_parameter=_string(data["target_parameter"], "target_parameter"),
        condition=_string(data["condition"], "condition"),
        action=_string(data["action"], "action"),
        produces_source=cast(RuleSource, source),
        question_template=_string(data["question_template"], "question_template"),
        alternatives=_strings(data.get("alternatives", ()), "alternatives"),
        default_value_mm=default,
    )


def _rules(value: object) -> tuple[RuleSpec, ...]:
    if not isinstance(value, list | tuple):
        raise TypeError("rules: ожидается список")
    return tuple(_rule(item) for item in value)


def _applicability(value: object) -> SkillApplicability:
    data = _object(value, "applicability", fields(SkillApplicability))
    disciplines = _strings(data["disciplines"], "disciplines")
    return SkillApplicability(
        disciplines=cast(tuple[Discipline, ...], disciplines),
        element_kinds=_strings(data["element_kinds"], "element_kinds"),
        predicates=_strings(data.get("predicates", ()), "predicates"),
    )


def _provenance(value: object) -> SkillProvenance:
    data = _object(value, "provenance", fields(SkillProvenance))
    return SkillProvenance(
        train_project_ids=_strings(data["train_project_ids"], "train_project_ids"),
        bureau_ids=_strings(data["bureau_ids"], "bureau_ids"),
        extracted_at=_string(data["extracted_at"], "extracted_at"),
    )


def _blind_eval(value: object) -> BlindEvalResult:
    data = _object(value, "blind_eval", fields(BlindEvalResult))

    def count(name: str) -> int:
        return _integer(data[name], name)

    def percent(name: str) -> float:
        return _number(data[name], name)

    return BlindEvalResult(
        holdout_project_ids=_strings(
            data["holdout_project_ids"], "holdout_project_ids"
        ),
        pre_rd_baseline_sha256=_string(
            data["pre_rd_baseline_sha256"], "pre_rd_baseline_sha256"
        ),
        baseline_recorded_before_rd=_boolean(
            data["baseline_recorded_before_rd"], "baseline_recorded_before_rd"
        ),
        false_positive_bodies=count("false_positive_bodies"),
        unconfirmed_in_accepted=count("unconfirmed_in_accepted"),
        per_bureau_precision=_numbers(
            data["per_bureau_precision"], "per_bureau_precision"
        ),
        refusal_rates=_numbers(data["refusal_rates"], "refusal_rates"),
        engineer_time_reduction_pct=percent("engineer_time_reduction_pct"),
        review_root_cause_reduction_pct=percent("review_root_cause_reduction_pct"),
    )


def manifest_to_dict(manifest: SkillManifest) -> dict[str, object]:
    """Представить манифест словарём, готовым для JSON."""
    return asdict(manifest)


def manifest_from_dict(data: Mapping[str, object]) -> SkillManifest:
    """Собрать манифест; лишние, пропущенные и неверные поля — ValueError."""
    record = _object(data, "manifest", fields(SkillManifest))
    blind_eval = record.get("blind_eval")
    return SkillManifest(
        schema_version=_integer(record["schema_version"], "schema_version"),
        id=_string(record["id"], "id"),
        version=_string(record["version"], "version"),
        sha256=_string(record["sha256"], "sha256"),
        status=cast(SkillStatus, _string(record["status"], "status")),
        applicability=_applicability(record["applicability"]),
        rules=_rules(record["rules"]),
        provenance=_provenance(record["provenance"]),
        blind_eval=None if blind_eval is None else _blind_eval(blind_eval),
    )


def write_manifest_json(path: Path, manifest: SkillManifest) -> None:
    """Записать manifest.json атомарно."""
    text = json.dumps(
        manifest_to_dict(manifest), ensure_ascii=False, indent=2, allow_nan=False
    )
    _write_text(path, text + "\n")


def read_manifest_json(path: Path) -> SkillManifest:
    """Прочитать manifest.json; хэш и гейты отдельно проверяет validate_package."""
    return manifest_from_dict(_load_object(path.read_text(encoding="utf-8")))
