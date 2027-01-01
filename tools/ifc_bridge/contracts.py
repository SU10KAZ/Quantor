"""Контракты связки ядра IFC с порталом, сверкой КР и изолированным воркером.

Без ifcopenshell (ADR-0035): модуль загружается в процессе портала.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from math import isfinite
from typing import Literal, TypedDict


@dataclass(frozen=True, slots=True)
class SectionContext:
    """Здание, в которое попадает результат ядра. Все величины - в мм."""

    building_key: str
    building_label: str
    default_storey_key: str = "L1"
    default_storey_label: str = "Этаж 1"
    # Отметка в системе здания: `offset_z_mm` к ней не прибавляется.
    default_storey_elevation_mm: float = 0.0
    offset_x_mm: float = 0.0
    offset_y_mm: float = 0.0
    offset_z_mm: float = 0.0

    def __post_init__(self) -> None:
        numbers = (
            self.default_storey_elevation_mm,
            self.offset_x_mm,
            self.offset_y_mm,
            self.offset_z_mm,
        )
        if not all(map(isfinite, numbers)):
            raise ValueError("section_context: число должно быть конечным")


@dataclass(frozen=True, slots=True)
class InventorySnapshot:
    """Отчёт `tools/cad_engine` об одной группе видов, проверенный по структуре."""

    section_key: str
    source_sha256: str
    revision_id: str
    source_views: tuple[str, ...]
    group: str
    elements: int
    ledger_sha256: str
    ifc_sha256: str
    clashes: tuple[object, ...] = ()
    face_counts: Mapping[str, int] = field(default_factory=dict)
    faces: tuple[object, ...] = ()
    raw: Mapping[str, object] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class WorkerReport:
    """Итог `verify_worker`. Готовность к сдаче не подтверждается никогда."""

    schema_version: int
    ifc_sha256: str
    size_bytes: int
    # None - ожидаемая геометрия не передана, тела не сверялись.
    verification_ok: bool | None
    checked_elements: int
    issues: tuple[str, ...]
    measured_volumes_m3: Mapping[str, float]
    moscow_content_verified: bool
    moscow_reference_view_ok: bool
    moscow_entities_ok: bool
    moscow_disallowed_entities: tuple[str, ...]
    moscow_schema_issues: tuple[str, ...]
    submission_ready: Literal[False] = False
    # Пары «класс IFC - количество», только ненулевые. Пусто - файл повреждён,
    # учитываемых классов в нём нет или отчёт записан до появления поля.
    model_inventory: tuple[tuple[str, int], ...] = ()
    assumption_count: int = 0


class ReviewArgs(TypedDict):
    """Аргументы `kr_acceptance.review`; PDF задаются своими SHA-256."""

    baseline: list[dict[str, object]]
    rebuilt: list[dict[str, object]]
    expected_pdf: list[str]
    parsed_pdf: list[str]
    verified: dict[str, dict[str, object]]
