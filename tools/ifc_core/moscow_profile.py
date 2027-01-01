"""Предконтроль IFC по профилю ЦИМ АГР Москвы (IFC4 ADD2 TC1, ReferenceView_V1.2).

Проверяется только сам файл: размер, синтаксис STEP, заголовок, сущности и схема.
Готовность к сдаче модуль не подтверждает: см. `UNCHECKED_SUBMISSION_ITEMS`.
"""

import importlib
import json
import logging
import re
from collections import Counter
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from typing import Any, Final, Literal, override

from ._rv12_entities import RV12_ENTITIES

MAX_MOSCOW_IFC_BYTES: Final[int] = 500_000_000
MAX_ENTITY_NAME_LENGTH: Final = 128
MAX_DISALLOWED_TYPES: Final = 256
MAX_ENTITY_COUNTS: Final = 1024
MAX_ISSUE_LENGTH: Final = 512
MAX_SCHEMA_ISSUE_BYTES: Final = 32 * 1024
DIAGNOSTICS_TRUNCATED: Final = "diagnostics_truncated"
# Класс состава модели и типы STEP, которые в него входят. Порядок - как в отчёте.
INVENTORY_TYPES: Final[tuple[tuple[str, tuple[str, ...]], ...]] = (
    ("IfcBuildingStorey", ("IFCBUILDINGSTOREY",)),
    ("IfcSlab", ("IFCSLAB", "IFCSLABSTANDARDCASE", "IFCSLABELEMENTEDCASE")),
    ("IfcWall", ("IFCWALL", "IFCWALLSTANDARDCASE", "IFCWALLELEMENTEDCASE")),
    ("IfcColumn", ("IFCCOLUMN", "IFCCOLUMNSTANDARDCASE")),
    ("IfcBeam", ("IFCBEAM", "IFCBEAMSTANDARDCASE")),
    ("IfcOpeningElement", ("IFCOPENINGELEMENT",)),
    ("IfcGrid", ("IFCGRID",)),
    ("IfcDoor", ("IFCDOOR",)),
    ("IfcWindow", ("IFCWINDOW",)),
    ("IfcStair", ("IFCSTAIR",)),
    ("IfcStairFlight", ("IFCSTAIRFLIGHT",)),
    ("IfcSpace", ("IFCSPACE",)),
    ("IfcCurtainWall", ("IFCCURTAINWALL",)),
    ("IfcCovering", ("IFCCOVERING",)),
    ("IfcMember", ("IFCMEMBER",)),
    ("IfcPlate", ("IFCPLATE",)),
    ("IfcRailing", ("IFCRAILING",)),
    ("IfcShadingDevice", ("IFCSHADINGDEVICE",)),
)
# Резервируем счётчики даже для классов состава вне Reference View.
_KNOWN_TYPES: Final = RV12_ENTITIES.union(*(types for _, types in INVENTORY_TYPES))
_MAX_UNKNOWN_TYPES: Final = MAX_ENTITY_COUNTS - len(_KNOWN_TYPES)

UNCHECKED_SUBMISSION_ITEMS: Final[tuple[str, ...]] = (
    "msk77_georeferencing",
    "moscow_psets_and_classification",
    "clashes_and_xml_schedules",
    "npm_vpm_fbx_package",
)

_CHUNK_BYTES: Final[int] = 1024 * 1024
# Незакрытая кавычка не должна собрать в памяти весь файл.
_MAX_STATEMENT_BYTES: Final[int] = 64 * 1024 * 1024
_MAX_SCHEMA_ISSUES: Final[int] = 100
_REFERENCE_VIEW: Final = "ViewDefinition [ReferenceView_V1.2]"

_STRUCTURE: Final[tuple[bytes, ...]] = (
    b"ISO-10303-21",
    b"HEADER",
    b"FILE_DESCRIPTION",
    b"FILE_NAME",
    b"FILE_SCHEMA",
    b"ENDSEC",
    b"DATA",
    b"ENDSEC",
    b"END-ISO-10303-21",
)
_RECORDS_STAGE: Final = 7

# Захватывающие квантификаторы исключают перебор на повреждённых файлах.
_STRING: Final = rb"'[^']*+(?:''[^']*+)*+'"
_STRINGS: Final = rb"\(\s*+" + _STRING + rb"\s*+(?:,\s*+" + _STRING + rb"\s*+)*+\)"
_ITEM: Final = rb"(?:" + _STRING + rb"|\$|\(\s*+\)|" + _STRINGS + rb")"
_HEADER_RECORDS: Final[dict[bytes, re.Pattern[bytes]]] = {
    b"FILE_DESCRIPTION": re.compile(
        rb"FILE_DESCRIPTION\s*+\(\s*+("
        + _STRINGS
        + rb")\s*+,\s*+"
        + _STRING
        + rb"\s*+\)"
    ),
    b"FILE_NAME": re.compile(
        rb"FILE_NAME\s*+\(\s*+(" + _ITEM + rb")\s*+(?:,\s*+" + _ITEM + rb"\s*+)*+\)"
    ),
    b"FILE_SCHEMA": re.compile(rb"FILE_SCHEMA\s*+\(\s*+(" + _STRINGS + rb")\s*+\)"),
}
_STRING_RE: Final = re.compile(_STRING)
_RECORD_RE: Final = re.compile(
    rb"#([0-9]{1,18})\s*+=\s*+([A-Z][A-Z0-9_]*+)\s*+\(([\s#$*,.()'\"+\-0-9A-Za-z_]*)\)"
)
_PAREN_RE: Final = re.compile(rb"[()]")
_DELIMITER_RE: Final = re.compile(rb"[';]|/\*")


@dataclass(frozen=True, slots=True)
class MoscowProfileReport:
    """Итог предконтроля. `content_verified` не означает готовность к сдаче."""

    ifc_sha256: str
    size_bytes: int
    size_ok: bool
    spf_ok: bool
    ifc4_ok: bool
    reference_view_ok: bool
    entities_ok: bool
    disallowed_entities: tuple[str, ...]
    entity_count: int
    schema_validated: bool
    schema_issues: tuple[str, ...]
    unchecked_submission_items: tuple[str, ...]
    content_verified: bool
    submission_ready: Literal[False] = False
    # Счёт по типам неполный при повреждении STEP или усечении сводки.
    # Общий entity_count учитывает каждую разобранную запись.
    entity_counts: tuple[tuple[str, int], ...] = ()
    entity_counts_truncated: bool = False


def _balanced(code: bytes) -> bool:
    depth = 0
    for paren in _PAREN_RE.findall(code):
        depth += 1 if paren == b"(" else -1
        if depth < 0:
            return False
    return depth == 0


class _SpfScanner:
    """Потоковый разбор STEP: в памяти только текущая запись и сводка по файлу."""

    def __init__(self) -> None:
        self.header: dict[bytes, tuple[str, ...]] = {}
        self.entity_types: Counter[str] = Counter()
        self.entity_count = 0
        self.entity_counts_truncated = False
        self._unknown_types = 0
        self._stage = 0
        self._broken = False
        self._in_string = False
        self._in_comment = False
        self._carry = b""
        self._parts: list[bytes] = []
        self._size = 0
        self._ids: dict[int, int] = {}

    @property
    def ok(self) -> bool:
        """Файл разобран целиком и без нарушений структуры."""
        return not self._broken and self._stage == len(_STRUCTURE)

    def feed(self, chunk: bytes) -> None:
        if b"\0" in chunk:
            self._broken = True
        data = self._carry + chunk
        self._carry = b""
        pos = 0
        while pos < len(data) and not self._broken:
            if self._stage == len(_STRUCTURE):
                self._broken = bool(data[pos:].strip())
                return
            if self._in_comment:
                pos = self._skip_comment(data, pos)
            elif self._in_string:
                # Удвоенный апостроф закрывает строку и сразу открывает её снова.
                end = data.find(b"'", pos) + 1
                self._in_string = end == 0
                end = end or len(data)
                self._keep(data[pos:end])
                pos = end
            else:
                pos = self._read_code(data, pos)

    def _skip_comment(self, data: bytes, pos: int) -> int:
        end = data.find(b"*/", pos)
        if end >= 0:
            self._in_comment = False
            return end + 2
        if data.endswith(b"*"):
            self._carry = b"*"
        return len(data)

    def _read_code(self, data: bytes, pos: int) -> int:
        match = _DELIMITER_RE.search(data, pos)
        if match is None:
            end = len(data)
            if data.endswith(b"/"):
                # Начало комментария могло попасть на стык чанков.
                self._carry = b"/"
                end -= 1
            self._keep(data[pos:end])
            return len(data)

        token = match[0]
        if token == b"'":
            self._keep(data[pos : match.end()])
            self._in_string = True
        elif token == b";":
            self._keep(data[pos : match.start()])
            self._finish_statement()
        else:
            self._keep(data[pos : match.start()] + b" ")
            self._in_comment = True
        return match.end()

    def _keep(self, part: bytes) -> None:
        self._size += len(part)
        if self._size > _MAX_STATEMENT_BYTES:
            self._broken = True
            self._parts.clear()
        else:
            self._parts.append(part)

    def _finish_statement(self) -> None:
        statement = b"".join(self._parts).strip()
        self._parts.clear()
        self._size = 0
        if not self._accept(statement):
            self._broken = True

    def _accept(self, statement: bytes) -> bool:
        if self._stage == _RECORDS_STAGE and statement != b"ENDSEC":
            return self._accept_record(statement)

        expected = _STRUCTURE[self._stage]
        pattern = _HEADER_RECORDS.get(expected)
        if pattern is None:
            if statement != expected:
                return False
        else:
            match = pattern.fullmatch(statement)
            if match is None:
                return False
            self.header[expected] = tuple(
                item[1:-1].replace(b"''", b"'").decode("latin-1")
                for item in _STRING_RE.findall(match[1])
            )
        self._stage += 1
        return True

    def _accept_record(self, statement: bytes) -> bool:
        match = _RECORD_RE.fullmatch(_STRING_RE.sub(b"''", statement))
        if match is None or not _balanced(match[3]):
            return False
        # Битовые группы по 64 номера: множество int на 500 МБ файла слишком велико.
        group, bit = divmod(int(match[1]), 64)
        seen = self._ids.get(group, 0)
        if seen >> bit & 1:
            return False
        self._ids[group] = seen | 1 << bit
        self.entity_count += 1
        start, end = match.span(2)
        if end - start > MAX_ENTITY_NAME_LENGTH:
            # Не декодируем целиком многомегабайтное имя. Точки невозможны в типе STEP.
            suffix = (
                "..." + sha256(memoryview(match.string)[start:end]).hexdigest()[:16]
            )
            prefix = match.string[start : start + MAX_ENTITY_NAME_LENGTH - len(suffix)]
            name = prefix.decode("ascii") + suffix
            self.entity_counts_truncated = True
        else:
            name = match[2].decode("ascii")
        if name not in _KNOWN_TYPES and name not in self.entity_types:
            if self._unknown_types >= _MAX_UNKNOWN_TYPES:
                self.entity_counts_truncated = True
                return True
            self._unknown_types += 1
        self.entity_types[name] += 1
        return True


class _IssueLogger(logging.Logger):
    """Собирает сообщения валидатора независимо от настроек logging в процессе."""

    def __init__(self) -> None:
        super().__init__("quantor.moscow_profile")
        self._issues: list[str] = []
        self._truncated = False
        self._remaining = MAX_SCHEMA_ISSUE_BYTES - len(
            json.dumps([DIAGNOSTICS_TRUNCATED])
        )

    @property
    def issues(self) -> tuple[str, ...]:
        if self._truncated:
            return (*self._issues[: _MAX_SCHEMA_ISSUES - 1], DIAGNOSTICS_TRUNCATED)
        return tuple(self._issues)

    @override
    def isEnabledFor(self, level: int) -> bool:
        return level >= logging.WARNING

    @override
    def handle(self, record: logging.LogRecord) -> None:
        if len(self._issues) >= _MAX_SCHEMA_ISSUES or self._remaining <= 0:
            self._truncated = True
            return
        message = record.getMessage().strip()
        if len(message) > MAX_ISSUE_LENGTH:
            message = message[: MAX_ISSUE_LENGTH - 3] + "..."
            self._truncated = True
        # json.dumps по умолчанию выдаёт ASCII. Два байта на запятую и пробел.
        self._remaining -= len(json.dumps(message)) + 2
        if self._remaining < 0:
            self._truncated = True
            return
        self._issues.append(message)


def _schema_issues(ifc_path: Path, project_count: int) -> tuple[str, ...]:
    """Проверить файл через ifcopenshell; пустой результат - нарушений нет."""
    try:
        ifcopenshell: Any = importlib.import_module("ifcopenshell")
        validator: Any = importlib.import_module("ifcopenshell.validate")
    except ImportError:
        return ("ifcopenshell_unavailable",)

    logger = _IssueLogger()
    try:
        # Путь, а не открытая модель: иначе теряются ошибки разбора из C++.
        validator.validate(str(ifc_path), logger)
    except (
        ifcopenshell.Error,
        OSError,
        RuntimeError,
        SystemError,
        LookupError,
        AttributeError,
        ArithmeticError,
        AssertionError,
        TypeError,
        ValueError,
    ) as exc:
        logger.error("проверка схемы прервана: %s: %s", type(exc).__name__, exc)
    if project_count != 1:
        logger.error("ожидался один IfcProject, найдено: %s", project_count)
    return logger.issues


def _is_reference_view(descriptions: tuple[str, ...]) -> bool:
    declared = [
        item.strip()
        for item in descriptions
        if item.strip().casefold().startswith("viewdefinition")
    ]
    return declared == [_REFERENCE_VIEW]


def check_moscow_ifc(
    ifc_path: Path,
    *,
    expected_sha256: str | None = None,
    max_bytes: int = MAX_MOSCOW_IFC_BYTES,
    run_ifcopenshell_validate: bool = True,
) -> MoscowProfileReport:
    """Проверить файл IFC по профилю Москвы.

    Нарушения попадают в отчёт. Исключения - только недоступный файл (`OSError`) и
    несовпадение хеша (`ValueError`). Замечаний схемы в отчёте не более 100,
    включая отметку об усечении. Правила WHERE валидатор не проверяет.
    """
    digest = sha256()
    size_bytes = 0
    scanner = _SpfScanner()
    with ifc_path.open("rb") as stream:
        while chunk := stream.read(_CHUNK_BYTES):
            digest.update(chunk)
            size_bytes += len(chunk)
            scanner.feed(chunk)
    ifc_sha256 = digest.hexdigest()
    if expected_sha256 is not None and expected_sha256.lower() != ifc_sha256:
        raise ValueError("ifc_sha256_mismatch")

    spf_ok = scanner.ok
    size_ok = size_bytes <= max_bytes
    ifc4_ok = scanner.header.get(b"FILE_SCHEMA") == ("IFC4",)
    reference_view_ok = _is_reference_view(scanner.header.get(b"FILE_DESCRIPTION", ()))
    disallowed = tuple(sorted(scanner.entity_types.keys() - RV12_ENTITIES))
    entities_ok = spf_ok and not disallowed and not scanner.entity_counts_truncated
    if scanner.entity_counts_truncated or len(disallowed) > MAX_DISALLOWED_TYPES:
        disallowed = (*disallowed[: MAX_DISALLOWED_TYPES - 1], DIAGNOSTICS_TRUNCATED)

    if not run_ifcopenshell_validate:
        schema_issues: tuple[str, ...] = ("validation_skipped",)
    elif not spf_ok:
        schema_issues = ("spf_invalid",)
    else:
        schema_issues = _schema_issues(ifc_path, scanner.entity_types["IFCPROJECT"])
    schema_validated = not schema_issues

    return MoscowProfileReport(
        ifc_sha256=ifc_sha256,
        size_bytes=size_bytes,
        size_ok=size_ok,
        spf_ok=spf_ok,
        ifc4_ok=ifc4_ok,
        reference_view_ok=reference_view_ok,
        entities_ok=entities_ok,
        disallowed_entities=disallowed,
        entity_count=scanner.entity_count,
        schema_validated=schema_validated,
        schema_issues=schema_issues,
        unchecked_submission_items=UNCHECKED_SUBMISSION_ITEMS,
        content_verified=(
            spf_ok
            and ifc4_ok
            and reference_view_ok
            and size_ok
            and entities_ok
            and schema_validated
            and not schema_issues
        ),
        entity_counts=tuple(sorted(scanner.entity_types.items())),
        entity_counts_truncated=scanner.entity_counts_truncated,
    )
