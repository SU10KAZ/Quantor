"""Классификатор расхождений между стадией П и эталонным IFC."""

import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Final, Literal, TypeVar, cast, get_args

from .skill_registry import (
    _boolean,
    _integer,
    _load_object,
    _number,
    _numbers,
    _object,
    _require_choice,
    _require_finite,
    _require_text,
    _string,
    _strings,
    _write_text,
)

DIFFERENCES_SCHEMA_VERSION: Final = 1
# Условный параметр: положение элемента относительно осей не сошлось.
AXIS_PARAMETER: Final = "axis_position"

MatchStatus = Literal["matched", "stage_p_only", "reference_only", "ambiguous"]
DifferenceClass = Literal[
    "read_error_p", "stage_rd_change", "bim_defect", "missing_decision_p"
]

_T = TypeVar("_T")

# Какие стороны обязаны присутствовать: (стадия П, IFC).
_PRESENCE: Final[Mapping[str, tuple[bool, bool]]] = {
    "matched": (True, True),
    "stage_p_only": (True, False),
    "reference_only": (False, True),
}


@dataclass(frozen=True, slots=True)
class MatchRecord:
    """Строка сопоставления элемента стадии П с элементом эталонного IFC."""

    element_key: str
    match_status: MatchStatus
    kind: str
    storey: str | None
    stage_p_present: bool
    ifc_present: bool
    stage_p_evidence_present: bool
    ifc_valid_solid: bool
    axis_match_ok: bool
    stage_p_mm: dict[str, float]
    ifc_mm: dict[str, float]
    parameter_diffs: dict[str, float]
    ifc_defect_codes: tuple[str, ...] = ()
    tolerance_mm: float = 10.0
    reference_global_id: str | None = None
    iou_2d: float | None = None
    centroid_distance_mm: float | None = None

    def __post_init__(self) -> None:
        _require_text("match", self.element_key, self.kind)
        _require_choice("match_status", self.match_status, get_args(MatchStatus))
        presence = (self.stage_p_present, self.ifc_present)
        if presence != _PRESENCE.get(self.match_status, presence):
            raise ValueError("match_status противоречит наличию элемента в П и IFC")
        if not any(presence):
            raise ValueError("match: элемента нет ни в П, ни в IFC")
        _require_finite("stage_p_mm", *self.stage_p_mm.values())
        _require_finite("ifc_mm", *self.ifc_mm.values())
        _require_finite("parameter_diffs", *self.parameter_diffs.values())
        _require_finite("tolerance_mm", self.tolerance_mm)
        if self.tolerance_mm < 0:
            raise ValueError("tolerance_mm не может быть отрицательным")


@dataclass(frozen=True, slots=True)
class DifferenceRecord:
    """Одно расхождение с классом причины; строка differences.v1.jsonl."""

    schema_version: int = field(default=DIFFERENCES_SCHEMA_VERSION, kw_only=True)
    element_key: str
    difference_class: DifferenceClass
    kind: str
    storey: str | None
    reason: str
    affected_parameters: tuple[str, ...]
    parameter_diffs: dict[str, float]
    ifc_defect_codes: tuple[str, ...]

    def __post_init__(self) -> None:
        if self.schema_version != DIFFERENCES_SCHEMA_VERSION:
            raise ValueError("schema_version: версия схемы не поддерживается")
        _require_choice(
            "difference_class", self.difference_class, get_args(DifferenceClass)
        )
        _require_finite("parameter_diffs", *self.parameter_diffs.values())


def _actual_diffs(record: MatchRecord) -> dict[str, float]:
    """Разница IFC - П; для общих параметров считается заново по размерам."""
    diffs = dict(record.parameter_diffs)
    for name in record.stage_p_mm.keys() & record.ifc_mm.keys():
        # Округление убирает шум вычитания, иначе он пересекал бы допуск.
        diffs[name] = round(record.ifc_mm[name] - record.stage_p_mm[name], 6)
    return dict(sorted(diffs.items()))


def _verdict(
    record: MatchRecord, exceeded: tuple[str, ...]
) -> tuple[DifferenceClass, str, tuple[str, ...]] | None:
    """Класс, причина и затронутые параметры по таблице classify_match."""
    evidence = record.stage_p_evidence_present
    differing = exceeded
    if not record.axis_match_ok:
        differing = (AXIS_PARAMETER, *exceeded)

    if record.ifc_present and (not record.ifc_valid_solid or record.ifc_defect_codes):
        return "bim_defect", "Тело IFC недействительно или имеет дефекты", differing

    # Без элемента П он точно есть в IFC: иначе запись не прошла бы проверку.
    if not record.stage_p_present and not evidence:
        reason = "Элемента нет в стадии П, источник решения не найден"
        return "missing_decision_p", reason, tuple(sorted(record.ifc_mm))
    undecided = tuple(sorted(record.ifc_mm.keys() - record.stage_p_mm.keys()))
    if record.match_status == "matched" and undecided:
        if not evidence:
            reason = "Параметр есть в IFC, но в стадии П не задан"
            return "missing_decision_p", reason, undecided
        reason = "Параметр есть в IFC и источник в П найден, но значение не прочитано"
        return "read_error_p", reason, undecided

    if not record.stage_p_present:
        reason = "Источник в стадии П есть, но элемент не прочитан"
        return "read_error_p", reason, tuple(sorted(record.ifc_mm))
    if record.match_status == "ambiguous":
        return "read_error_p", "Сопоставление с IFC неоднозначно", differing
    if evidence and not record.axis_match_ok:
        reason = "Привязка к осям прочитана не так, как в IFC"
        return "read_error_p", reason, differing
    if record.match_status == "stage_p_only":
        if evidence and exceeded:
            reason = "Лишний элемент П расходится по размерам, изменение РД не доказано"
            return "read_error_p", reason, exceeded
        reason = "Элемент стадии П отсутствует в РД"
        return "stage_rd_change", reason, tuple(sorted(record.stage_p_mm))

    if differing:
        return "stage_rd_change", "Параметры в РД отличаются от стадии П", differing
    return None


def classify_match(record: MatchRecord) -> DifferenceRecord | None:
    """Определить причину расхождения; None — элемент совпал в пределах допуска.

    Срабатывает первая подходящая строка:

    1. bim_defect — элемент IFC есть, но тело недействительно или есть коды дефектов:
       размерам такого тела верить нельзя.
    2. missing_decision_p — элемента нет в П и нет источника; либо в сопоставленной
       паре параметр есть только в IFC, а источника в П нет.
    3. read_error_p — источник в П есть, а элемент не прочитан; сопоставление
       неоднозначно; при наличии источника не сошлись оси; лишний элемент П
       (stage_p_only) с источником и расхождением размеров сверх допуска.
    4. stage_rd_change — прочие лишние элементы П (в РД удалены); сопоставленная пара
       с расхождением сверх допуска либо, без источника в П, с несовпадением осей.

    Если в сопоставленной паре параметр есть в IFC, а в П отсутствует при
    найденном источнике, это считается read_error_p (пропуск при чтении).
    """
    diffs = _actual_diffs(record)
    exceeded = tuple(
        name for name, diff in diffs.items() if abs(diff) > record.tolerance_mm
    )
    verdict = _verdict(record, exceeded)
    if verdict is None:
        return None
    difference_class, reason, affected_parameters = verdict
    return DifferenceRecord(
        element_key=record.element_key,
        difference_class=difference_class,
        kind=record.kind,
        storey=record.storey,
        reason=reason,
        affected_parameters=affected_parameters,
        parameter_diffs=diffs,
        ifc_defect_codes=record.ifc_defect_codes,
    )


def _sort_key(record: DifferenceRecord) -> tuple[str, str, str, str]:
    return (
        record.difference_class,
        record.kind,
        record.storey or "",
        record.element_key,
    )


def classify_matches(records: Sequence[MatchRecord]) -> tuple[DifferenceRecord, ...]:
    """Классифицировать все записи; порядок: класс, вид, этаж, ключ."""
    found = (classify_match(record) for record in records)
    return tuple(sorted((item for item in found if item is not None), key=_sort_key))


def _class_counts(records: Sequence[DifferenceRecord]) -> dict[str, int]:
    counts: dict[str, int] = dict.fromkeys(get_args(DifferenceClass), 0)
    for record in records:
        counts[record.difference_class] += 1
    return counts


def summarize_differences(records: Sequence[DifferenceRecord]) -> dict[str, object]:
    """Число расхождений по классам, параметрам и видам элементов.

    Суммарного объёма здесь нет намеренно: плюсы и минусы разных причин
    погасили бы друг друга и скрыли ошибки.
    """
    names = sorted({name for item in records for name in item.affected_parameters})
    kinds = sorted({item.kind for item in records})
    return {
        "schema_version": DIFFERENCES_SCHEMA_VERSION,
        "by_class": _class_counts(records),
        "by_parameter": {
            name: _class_counts([r for r in records if name in r.affected_parameters])
            for name in names
        },
        "by_kind": {
            kind: _class_counts([r for r in records if r.kind == kind])
            for kind in kinds
        },
    }


def _storey(value: object) -> str | None:
    return None if value is None else _string(value, "storey")


def match_record_from_dict(data: Mapping[str, object]) -> MatchRecord:
    """Собрать запись; лишние, пропущенные и неверные поля — ValueError."""
    record = _object(data, "match", fields(MatchRecord))

    def flag(name: str) -> bool:
        return _boolean(record[name], name)

    status = _string(record["match_status"], "match_status")
    return MatchRecord(
        element_key=_string(record["element_key"], "element_key"),
        match_status=cast(MatchStatus, status),
        kind=_string(record["kind"], "kind"),
        storey=_storey(record["storey"]),
        stage_p_present=flag("stage_p_present"),
        ifc_present=flag("ifc_present"),
        stage_p_evidence_present=flag("stage_p_evidence_present"),
        ifc_valid_solid=flag("ifc_valid_solid"),
        axis_match_ok=flag("axis_match_ok"),
        stage_p_mm=_numbers(record["stage_p_mm"], "stage_p_mm"),
        ifc_mm=_numbers(record["ifc_mm"], "ifc_mm"),
        parameter_diffs=_numbers(record["parameter_diffs"], "parameter_diffs"),
        ifc_defect_codes=_strings(
            record.get("ifc_defect_codes", ()), "ifc_defect_codes"
        ),
        tolerance_mm=_number(record.get("tolerance_mm", 10.0), "tolerance_mm"),
        reference_global_id=(
            None
            if record.get("reference_global_id") is None
            else _string(record["reference_global_id"], "reference_global_id")
        ),
        iou_2d=(
            None
            if record.get("iou_2d") is None
            else _number(record["iou_2d"], "iou_2d")
        ),
        centroid_distance_mm=(
            None
            if record.get("centroid_distance_mm") is None
            else _number(record["centroid_distance_mm"], "centroid_distance_mm")
        ),
    )


def _difference_from_dict(data: Mapping[str, object]) -> DifferenceRecord:
    record = _object(data, "difference", fields(DifferenceRecord))
    # В файле версия обязательна, хотя в коде у неё есть значение по умолчанию.
    version = _integer(record.get("schema_version"), "schema_version")
    difference_class = _string(record["difference_class"], "difference_class")
    return DifferenceRecord(
        schema_version=version,
        element_key=_string(record["element_key"], "element_key"),
        difference_class=cast(DifferenceClass, difference_class),
        kind=_string(record["kind"], "kind"),
        storey=_storey(record["storey"]),
        reason=_string(record["reason"], "reason"),
        affected_parameters=_strings(
            record["affected_parameters"], "affected_parameters"
        ),
        parameter_diffs=_numbers(record["parameter_diffs"], "parameter_diffs"),
        ifc_defect_codes=_strings(record["ifc_defect_codes"], "ifc_defect_codes"),
    )


def _read_jsonl(
    path: Path, parse: Callable[[Mapping[str, object]], _T]
) -> tuple[_T, ...]:
    """Прочитать JSONL; ошибка называет номер строки, но не её содержимое."""
    items: list[_T] = []
    # Не splitlines(): он режет и по U+2028, допустимому внутри строки JSON.
    lines = path.read_text(encoding="utf-8").split("\n")
    for number, line in enumerate(lines, start=1):
        if not line.strip():
            continue
        try:
            items.append(parse(_load_object(line)))
        except ValueError as error:
            raise ValueError(f"строка {number}: {error}") from error
    return tuple(items)


def read_matches_jsonl(path: Path) -> tuple[MatchRecord, ...]:
    """Прочитать записи сопоставления в порядке файла."""
    return _read_jsonl(path, match_record_from_dict)


def write_differences_jsonl(path: Path, records: Sequence[DifferenceRecord]) -> None:
    """Записать differences.v1.jsonl атомарно, сохранив порядок записей."""
    lines = [
        json.dumps(asdict(record), ensure_ascii=False, sort_keys=True, allow_nan=False)
        for record in records
    ]
    _write_text(path, "".join(f"{line}\n" for line in lines))


def read_differences_jsonl(path: Path) -> tuple[DifferenceRecord, ...]:
    """Прочитать differences.v1.jsonl в порядке файла."""
    return _read_jsonl(path, _difference_from_dict)
