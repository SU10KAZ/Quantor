"""Синтетические таблицы усилий для режима Б."""

import csv
import hashlib
import io
import json
import math
from dataclasses import asdict, replace
from typing import Literal, cast

import pytest

from tools.ifc_structural.lira_scad_import import (
    MAX_FILE_BYTES,
    MAX_ROWS,
    ForceImportMetadata,
    ImportedElementForce,
    parse_force_table_bytes,
    parse_force_table_csv,
    parse_force_table_json,
)

FileFormat = Literal["csv", "json"]
META = ForceImportMetadata(
    software="LIRA-SAPR",
    software_version="2025.1",
    moment_unit="kNm/m",
    coord_unit="m",
    sign_convention="Растяжение снизу положительно",
    local_axes="X вправо, Y вверх",
    load_combination="РСУ 1",
    includes_gamma_f=False,
)
ROW: dict[str, object] = {
    "element_id": "Э-01",
    "x": 1500,
    "y": -250,
    "area_m2": 0.75,
    "mx": 2.5,
    "my": -4,
    "mxy": -0.125,
}
INJECTIONS = ("=CMD", "+1+1", "@SUM", "\t=1", "\rCMD", "\tCMD", "  =1")
TEXT_FIELDS = tuple(name for name in asdict(META) if name != "includes_gamma_f")


def _table(file_format: FileFormat, *rows: dict[str, object]) -> bytes:
    if file_format == "json":
        return json.dumps(rows, ensure_ascii=False).encode()
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=list(rows[0] if rows else ROW))
    writer.writeheader()
    writer.writerows(rows)
    return stream.getvalue().encode()


@pytest.mark.parametrize("software", ["LIRA-SAPR", "SCAD++"])
@pytest.mark.parametrize("file_format", ["csv", "json"])
def test_bom_combinations_and_source_hash(
    software: Literal["LIRA-SAPR", "SCAD++"], file_format: FileFormat
) -> None:
    metadata = replace(META, software=software, includes_gamma_f=True)
    first = ROW | {"load_combination": "РСУ 2"}
    second = ROW | {"load_combination": "РСУ 1", "mx": -17.25}
    raw = _table(file_format, first, second)
    data = b"\xef\xbb\xbf" + raw
    parse = parse_force_table_csv if file_format == "csv" else parse_force_table_json
    result = parse(data, metadata)
    assert result == parse_force_table_bytes(data, metadata, file_format=file_format)
    assert result.metadata == metadata
    assert result.format == file_format
    assert result.gamma_f_applied == 1.0
    assert result.source_sha256 == hashlib.sha256(data).hexdigest()
    assert result.source_sha256 != parse(raw, metadata).source_sha256
    assert result.rows == (
        ImportedElementForce("Э-01", 1500, -250, 0.75, 2.5, -4, -0.125, "РСУ 2"),
        ImportedElementForce("Э-01", 1500, -250, 0.75, -17.25, -4, -0.125, "РСУ 1"),
    )


@pytest.mark.parametrize("file_format", ["csv", "json"])
@pytest.mark.parametrize(("unit", "factor"), [("tm/m", 9.80665), ("Nm/m", 0.001)])
def test_units_and_gamma_f(
    file_format: FileFormat, unit: Literal["tm/m", "Nm/m"], factor: float
) -> None:
    metadata = replace(META, moment_unit=unit, coord_unit="mm")
    result = parse_force_table_bytes(
        _table(file_format, ROW), metadata, file_format=file_format, apply_gamma_f=1.2
    )
    assert result.gamma_f_applied == 1.2
    assert result.rows == (
        ImportedElementForce(
            "Э-01",
            1.5,
            -0.25,
            0.75,
            2.5 * factor * 1.2,
            -4 * factor * 1.2,
            -0.125 * factor * 1.2,
            metadata.load_combination,
        ),
    )


@pytest.mark.parametrize("file_format", ["csv", "json"])
def test_moments_preserved_exactly_in_input_order(file_format: FileFormat) -> None:
    moments = [(1e-13, -25.75, 6.7), (-9123.5678912345, 0.0, 1e-14), (0.1, 2.5, -3.2)]
    rows = [
        ROW | {"element_id": name, "mx": mx, "my": my, "mxy": mxy}
        for name, (mx, my, mxy) in zip(("-2", "03", "01"), moments, strict=True)
    ]
    result = parse_force_table_bytes(
        _table(file_format, *rows), META, file_format=file_format
    )
    assert [row.element_id for row in result.rows] == ["-2", "03", "01"]
    assert [
        (r.mx_knm_per_m, r.my_knm_per_m, r.mxy_knm_per_m) for r in result.rows
    ] == moments


@pytest.mark.parametrize("field", tuple(asdict(META)))
def test_metadata_requires_every_field(field: str) -> None:
    values = asdict(META)
    del values[field]
    with pytest.raises(TypeError, match=field):
        ForceImportMetadata(**values)


@pytest.mark.parametrize("field", TEXT_FIELDS)
@pytest.mark.parametrize("value", ["", " \t ", None, 123, *INJECTIONS])
def test_metadata_requires_safe_text(field: str, value: object) -> None:
    values = asdict(META)
    values[field] = value
    with pytest.raises(ValueError, match=field):
        ForceImportMetadata(**values)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("software", "SCAD"),
        ("software", " LIRA-SAPR"),
        ("moment_unit", "kNm"),
        ("coord_unit", "cm"),
        ("includes_gamma_f", 0),
        ("includes_gamma_f", 1),
        ("includes_gamma_f", "False"),
        ("includes_gamma_f", None),
    ],
)
def test_metadata_rejects_unknown_units_software_and_non_bool(
    field: str, value: object
) -> None:
    values = asdict(META)
    values[field] = value
    with pytest.raises(ValueError, match=field):
        ForceImportMetadata(**values)


@pytest.mark.parametrize("file_format", ["csv", "json"])
def test_gamma_f_cannot_be_applied_twice(file_format: FileFormat) -> None:
    data = _table(file_format, ROW)
    metadata = replace(META, includes_gamma_f=True)
    with pytest.raises(
        ValueError, match="Нельзя повторно умножать на gamma_f: усилия уже расчётные"
    ):
        parse_force_table_bytes(
            data, metadata, file_format=file_format, apply_gamma_f=1.2
        )
    parse_force_table_bytes(
        data, metadata, file_format=file_format, apply_gamma_f=1.0 + 5e-13
    )
    with pytest.raises(ValueError, match="gamma_f"):
        parse_force_table_bytes(
            data, metadata, file_format=file_format, apply_gamma_f=1.0 + 2e-12
        )


@pytest.mark.parametrize(
    "factor", [0, -0.1, math.nan, math.inf, -math.inf, True, 10**400]
)
def test_invalid_gamma_f(factor: float) -> None:
    with pytest.raises(ValueError, match="gamma_f"):
        parse_force_table_csv(_table("csv", ROW), META, apply_gamma_f=factor)


@pytest.mark.parametrize("file_format", ["csv", "json"])
def test_limits_are_inclusive(file_format: FileFormat) -> None:
    assert MAX_FILE_BYTES == 10 * 1024 * 1024
    assert MAX_ROWS == 200_000
    parse = parse_force_table_csv if file_format == "csv" else parse_force_table_json
    data = _table(file_format, ROW, ROW | {"element_id": "Э-02"})
    assert len(parse(data, META, max_bytes=len(data), max_rows=2).rows) == 2
    with pytest.raises(ValueError, match="байт"):
        parse(data, META, max_bytes=len(data) - 1)
    with pytest.raises(ValueError, match="строк"):
        parse(data, META, max_rows=1)


def test_csv_stops_at_row_limit_before_malformed_tail() -> None:
    data = _table("csv", ROW, ROW | {"element_id": "Э-02"}) + b'"open'
    with pytest.raises(ValueError, match="Число строк"):
        parse_force_table_csv(data, META, max_rows=1)


@pytest.mark.parametrize("file_format", ["csv", "json"])
def test_empty_or_duplicate_rows(file_format: FileFormat) -> None:
    with pytest.raises(ValueError, match="пуста"):
        parse_force_table_bytes(_table(file_format), META, file_format=file_format)
    data = _table(file_format, ROW, ROW | {"mx": 17.5})
    with pytest.raises(ValueError, match="повторяет"):
        parse_force_table_bytes(data, META, file_format=file_format)


@pytest.mark.parametrize("file_format", ["csv", "json"])
@pytest.mark.parametrize("field", tuple(ROW))
def test_missing_required_column(file_format: FileFormat, field: str) -> None:
    row = ROW.copy()
    del row[field]
    with pytest.raises(ValueError, match=field):
        parse_force_table_bytes(_table(file_format, row), META, file_format=file_format)


@pytest.mark.parametrize("file_format", ["csv", "json"])
@pytest.mark.parametrize("field", ["element_id", "load_combination"])
@pytest.mark.parametrize("text", [*INJECTIONS, "", "   "])
def test_unsafe_text_cells(file_format: FileFormat, field: str, text: str) -> None:
    data = _table(file_format, ROW | {field: text})
    with pytest.raises(ValueError, match=field):
        parse_force_table_bytes(data, META, file_format=file_format)


@pytest.mark.parametrize(
    "element_id", ["-=1", "-  =1", "  -SUM(A1)", "-1+1", "-1-2", "-1<2"]
)
def test_minus_formula_in_element_id(element_id: str) -> None:
    with pytest.raises(ValueError, match="element_id"):
        parse_force_table_csv(_table("csv", ROW | {"element_id": element_id}), META)


@pytest.mark.parametrize("file_format", ["csv", "json"])
@pytest.mark.parametrize("field", ["x", "y", "area_m2", "mx", "my", "mxy"])
@pytest.mark.parametrize("value", ["NaN", "Inf", "-Inf", "1e999", "=1+2", ""])
def test_invalid_number(file_format: FileFormat, field: str, value: str) -> None:
    with pytest.raises(ValueError, match=field):
        parse_force_table_bytes(
            _table(file_format, ROW | {field: value}), META, file_format=file_format
        )


@pytest.mark.parametrize("file_format", ["csv", "json"])
@pytest.mark.parametrize("area", [0, -0.1])
def test_nonpositive_area(file_format: FileFormat, area: float) -> None:
    with pytest.raises(ValueError, match="area_m2"):
        parse_force_table_bytes(
            _table(file_format, ROW | {"area_m2": area}), META, file_format=file_format
        )


def test_json_object_and_combination_fallback() -> None:
    data = json.dumps({"rows": [ROW, ROW | {"load_combination": "РСУ 2"}]}).encode()
    assert [r.load_combination for r in parse_force_table_json(data, META).rows] == [
        META.load_combination,
        "РСУ 2",
    ]
    duplicate = json.dumps(
        {"rows": [ROW, ROW | {"load_combination": META.load_combination}]}
    ).encode()
    with pytest.raises(ValueError, match="повторяет"):
        parse_force_table_json(duplicate, META)


@pytest.mark.parametrize("constant", [math.nan, math.inf, -math.inf])
def test_json_rejects_nonstandard_constants_even_in_extra_fields(
    constant: float,
) -> None:
    data = json.dumps({"rows": [ROW], "extra": constant}).encode()
    with pytest.raises(ValueError, match="константа JSON"):
        parse_force_table_json(data, META)


@pytest.mark.parametrize(
    "data", [b"null", b"1", b"{}", b'{"rows":{}}', b"[null]", b'{"rows":[],"rows":[]}']
)
def test_invalid_json_structure(data: bytes) -> None:
    with pytest.raises(ValueError):
        parse_force_table_json(data, META)


@pytest.mark.parametrize("value", [True, None, [], {}, 10**400])
def test_json_rejects_invalid_numeric_types_and_overflow(value: object) -> None:
    with pytest.raises(ValueError, match="mx"):
        parse_force_table_json(_table("json", ROW | {"mx": value}), META)


def test_overflow_after_unit_conversion() -> None:
    with pytest.raises(ValueError, match="my"):
        parse_force_table_csv(
            _table("csv", ROW | {"my": 1e308}), replace(META, moment_unit="tm/m")
        )


def test_invalid_csv_and_unknown_format() -> None:
    data = _table("csv", ROW)
    with pytest.raises(ValueError, match="колонок"):
        parse_force_table_csv(data.replace(b"x,y", b"x,x"), META)
    with pytest.raises(ValueError, match="CSV"):
        parse_force_table_csv(data + b'"open', META)
    with pytest.raises(ValueError, match="CSV"):
        parse_force_table_csv(data + b"1,2,3,4,5,6,7,8\n", META)
    with pytest.raises(ValueError, match="форматы"):
        parse_force_table_bytes(data, META, file_format=cast(FileFormat, "xlsx"))
