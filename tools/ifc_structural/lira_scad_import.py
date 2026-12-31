"""Режим Б. Импорт усилий по элементам без пересчёта схемы и сглаживания."""

import csv
import hashlib
import io
import json
import math
import typing
from dataclasses import dataclass
from typing import Final, Literal, NoReturn

MAX_FILE_BYTES: Final = 10 * 1024 * 1024
MAX_ROWS: Final = 200_000
ALLOWED_SOFTWARE: Final = ("LIRA-SAPR", "SCAD++")
MOMENT_UNIT_TO_KNM_PER_M: Final = {"kNm/m": 1.0, "tm/m": 9.80665, "Nm/m": 0.001}
COORD_UNIT_TO_M: Final = {"m": 1.0, "mm": 0.001}

_REQUIRED_COLUMNS: Final = frozenset(
    ("element_id", "x", "y", "area_m2", "mx", "my", "mxy")
)


def _invalid_field(name: str, expected: str) -> ValueError:
    return ValueError(f"Поле {name} требует {expected}")


def _require_text(name: str, value: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise _invalid_field(name, "непустую строку")
    text = value.lstrip()
    if value.lstrip(" ").startswith(("\t", "\r")) or text.startswith(("=", "+", "@")):
        raise ValueError(f"Недопустимое начало поля {name}")
    # Отрицательный номер элемента допустим, выражение после минуса — нет.
    if name == "element_id" and text.startswith("-"):
        tail = text[1:].lstrip()
        subtraction = tail[:1].isdigit() and "-" in tail
        if subtraction or any(symbol in tail for symbol in "=+@()|*/^&!<>%"):
            raise ValueError("Формула в поле element_id")


def _require_finite(name: str, value: float) -> None:
    if isinstance(value, bool) or not isinstance(value, (float, int)):
        raise _invalid_field(name, "конечное число")
    try:
        finite = math.isfinite(value)
    except OverflowError as exc:
        raise _invalid_field(name, "конечное число") from exc
    if not finite:
        raise _invalid_field(name, "конечное число")


@dataclass(frozen=True, slots=True)
class ForceImportMetadata:
    """Обязательные сведения о расчёте и соглашениях исходной таблицы."""

    software: Literal["LIRA-SAPR", "SCAD++"]
    software_version: str
    moment_unit: Literal["kNm/m", "tm/m", "Nm/m"]
    coord_unit: Literal["m", "mm"]
    sign_convention: str
    local_axes: str
    load_combination: str
    includes_gamma_f: bool

    def __post_init__(self) -> None:
        _require_text("software", self.software)
        _require_text("software_version", self.software_version)
        _require_text("moment_unit", self.moment_unit)
        _require_text("coord_unit", self.coord_unit)
        _require_text("sign_convention", self.sign_convention)
        _require_text("local_axes", self.local_axes)
        _require_text("load_combination", self.load_combination)
        if self.software not in ALLOWED_SOFTWARE:
            raise ValueError("Неизвестная программа в поле software")
        if self.moment_unit not in MOMENT_UNIT_TO_KNM_PER_M:
            raise ValueError("Неизвестная единица момента в поле moment_unit")
        if self.coord_unit not in COORD_UNIT_TO_M:
            raise ValueError("Неизвестная единица координат в поле coord_unit")
        if not isinstance(self.includes_gamma_f, bool):
            raise _invalid_field("includes_gamma_f", "логическое значение")


@dataclass(frozen=True, slots=True)
class ImportedElementForce:
    """Усилия одного элемента для одного сочетания нагрузок."""

    element_id: str
    x_m: float
    y_m: float
    area_m2: float
    mx_knm_per_m: float
    my_knm_per_m: float
    mxy_knm_per_m: float
    load_combination: str

    def __post_init__(self) -> None:
        _require_text("element_id", self.element_id)
        _require_text("load_combination", self.load_combination)
        _require_finite("x_m", self.x_m)
        _require_finite("y_m", self.y_m)
        _require_finite("area_m2", self.area_m2)
        _require_finite("mx_knm_per_m", self.mx_knm_per_m)
        _require_finite("my_knm_per_m", self.my_knm_per_m)
        _require_finite("mxy_knm_per_m", self.mxy_knm_per_m)
        if self.area_m2 <= 0:
            raise ValueError("Площадь area_m2 должна быть положительной")


@dataclass(frozen=True, slots=True)
class ForceImportResult:
    metadata: ForceImportMetadata
    source_sha256: str
    rows: tuple[ImportedElementForce, ...]
    gamma_f_applied: float
    format: Literal["csv", "json"]


def _csv_rows(data: bytes) -> typing.Iterator[object]:
    with io.TextIOWrapper(io.BytesIO(data), encoding="utf-8-sig", newline="") as stream:
        try:
            reader = csv.DictReader(stream, strict=True)
            columns = reader.fieldnames or []
            if len(columns) != len(set(columns)):
                raise ValueError("Повторяющиеся имена колонок CSV")
            for row in reader:
                if None in row:
                    raise ValueError(f"Лишние ячейки в строке CSV {reader.line_num}")
                yield row
        except csv.Error as exc:
            raise ValueError("Некорректная таблица CSV") from exc


def _reject_constant(value: str) -> NoReturn:
    raise ValueError(f"Недопустимая константа JSON {value}")


def _json_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("Повторяющиеся ключи JSON")
    return result


def _json_rows(data: bytes) -> list[object]:
    try:
        document: object = json.loads(
            data.decode("utf-8-sig"),
            parse_constant=_reject_constant,
            object_pairs_hook=_json_object,
        )
    except RecursionError as exc:
        raise ValueError("Превышена глубина вложенности JSON") from exc
    if isinstance(document, dict):
        document = document.get("rows")
    if isinstance(document, list):
        return document
    raise ValueError("Ожидается массив JSON или объект с массивом rows")


def _number(row: dict[str, object], name: str) -> float:
    value = row[name]
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        raise _invalid_field(name, "число")
    try:
        return float(value)
    except (ValueError, OverflowError) as exc:
        raise ValueError(f"Некорректное число в поле {name}") from exc


def _parse_row(
    row: object, metadata: ForceImportMetadata, gamma_f: float
) -> ImportedElementForce:
    if not isinstance(row, dict):
        raise TypeError("Строка таблицы должна быть объектом")
    missing = _REQUIRED_COLUMNS.difference(row)
    if missing:
        raise ValueError(f"Отсутствуют поля {', '.join(sorted(missing))}")

    element_id = row["element_id"]
    combination = row.get("load_combination", metadata.load_combination)
    if not isinstance(element_id, str) or not isinstance(combination, str):
        raise TypeError("Поля element_id и load_combination должны быть строками")

    coord = COORD_UNIT_TO_M[metadata.coord_unit]
    moment = MOMENT_UNIT_TO_KNM_PER_M[metadata.moment_unit]
    return ImportedElementForce(
        element_id=element_id,
        x_m=_number(row, "x") * coord,
        y_m=_number(row, "y") * coord,
        area_m2=_number(row, "area_m2"),
        mx_knm_per_m=_number(row, "mx") * moment * gamma_f,
        my_knm_per_m=_number(row, "my") * moment * gamma_f,
        mxy_knm_per_m=_number(row, "mxy") * moment * gamma_f,
        load_combination=combination,
    )


def parse_force_table_bytes(
    data: bytes,
    metadata: ForceImportMetadata,
    *,
    file_format: Literal["csv", "json"],
    apply_gamma_f: float = 1.0,
    max_bytes: int = MAX_FILE_BYTES,
    max_rows: int = MAX_ROWS,
) -> ForceImportResult:
    """Проверить всю таблицу и сохранить исходный порядок строк и хеш файла."""
    if len(data) > max_bytes:
        raise ValueError(f"Размер файла превышает {max_bytes} байт")
    _require_finite("apply_gamma_f", apply_gamma_f)
    if apply_gamma_f <= 0:
        raise ValueError("Коэффициент apply_gamma_f должен быть положительным")
    if metadata.includes_gamma_f and not math.isclose(
        apply_gamma_f, 1.0, rel_tol=0.0, abs_tol=1e-12
    ):
        raise ValueError("Нельзя повторно умножать на gamma_f: усилия уже расчётные")

    records: typing.Iterable[object]
    if file_format == "csv":
        records = _csv_rows(data)
    elif file_format == "json":
        records = _json_rows(data)
    else:
        raise ValueError("Допустимы только форматы csv и json")

    rows: list[ImportedElementForce] = []
    seen: set[tuple[str, str]] = set()
    for row_count, record in enumerate(records, start=1):
        if row_count > max_rows:
            raise ValueError(f"Число строк превышает {max_rows}")
        try:
            force = _parse_row(record, metadata, apply_gamma_f)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Строка данных {row_count}. {exc}") from exc
        key = (force.element_id.strip(), force.load_combination.strip())
        if key in seen:
            raise ValueError(
                f"Строка данных {row_count} повторяет элемент в том же сочетании"
            )
        seen.add(key)
        rows.append(force)
    if not rows:
        raise ValueError("Таблица усилий пуста")
    return ForceImportResult(
        metadata=metadata,
        source_sha256=hashlib.sha256(data).hexdigest(),
        rows=tuple(rows),
        gamma_f_applied=apply_gamma_f,
        format=file_format,
    )


def parse_force_table_csv(
    data: bytes,
    metadata: ForceImportMetadata,
    *,
    apply_gamma_f: float = 1.0,
    max_bytes: int = MAX_FILE_BYTES,
    max_rows: int = MAX_ROWS,
) -> ForceImportResult:
    return parse_force_table_bytes(
        data,
        metadata,
        file_format="csv",
        apply_gamma_f=apply_gamma_f,
        max_bytes=max_bytes,
        max_rows=max_rows,
    )


def parse_force_table_json(
    data: bytes,
    metadata: ForceImportMetadata,
    *,
    apply_gamma_f: float = 1.0,
    max_bytes: int = MAX_FILE_BYTES,
    max_rows: int = MAX_ROWS,
) -> ForceImportResult:
    return parse_force_table_bytes(
        data,
        metadata,
        file_format="json",
        apply_gamma_f=apply_gamma_f,
        max_bytes=max_bytes,
        max_rows=max_rows,
    )
