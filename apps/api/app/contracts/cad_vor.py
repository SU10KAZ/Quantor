"""Контракты ВОР Заказчика в контуре «Конструкции CAD» (ADR-0038 п. 5).

ВОР - объект сверки: количества строк отдаются только для показа рядом и с количествами CAD не
сравниваются (ВОР на весь объект, лист - его часть). Не определено - `None`, а не 0.
"""

from __future__ import annotations

from datetime import datetime
from typing import Final, Literal
from uuid import UUID

from pydantic import BaseModel, Field

from app.contracts.cad_constructions import CadConstructionKind, CadGroupElement, CadMaterial
from app.models.cad_vor import GROUP_KEY_MAX as GROUP_KEY_MAX

EXTENDED_GROUP_PREFIXES: Final = (
    "kr",
    "infill",
    "lift_door",
    "lift_shaft",
    "stair_flight",
    "stair_landing",
    "facade",
)
# Pydantic не поддерживает опережающую проверку длины. Вычитаем из лимита префикс и разделитель.
_EXTENDED_GROUP_PATTERN: Final = "|".join(
    rf"{prefix}\|[A-Za-z0-9_.:|+-]{{1,{GROUP_KEY_MAX - len(prefix) - 1}}}"
    for prefix in EXTENDED_GROUP_PREFIXES
)

# Вид, толщина (мм, целая или с долей), материал (может быть пустым): `masonry|100|brick_solid`.
# Монолитные перемычки над проёмами — с суффиксом: `monolith_wall|200|monolith_concrete|lintel`.
# Двери, отделка МОП и кровля (заполнение ВОР): `door|<хеш типа>|900x2100`,
# `finish|walls|<хеш слоя>`, `roof|<хеш слоя>`, мокрые помещения - `wet|<хеш состава и основания>`,
# подземная гидроизоляция - `underground|<вид части>|<хеш состава и основания>`;
# человекочитаемое название лежит в объекте сверки, а не в ключе (ключ - ASCII и короткий).
GROUP_KEY_PATTERN: Final = (
    r"^(?:(?:masonry|monolith_wall|monolith_pylon|monolith_column|frame_partition|floor_slab)"
    r"\|[0-9]{1,4}(?:\.[0-9]{1,3})?\|[a-z_]{0,40}(?:\|lintel)?"
    r"|door\|[0-9a-f]{0,12}\|[0-9]{1,5}x(?:[0-9]{1,5}|n)"
    r"|finish\|(?:floor|walls|ceiling)\|[0-9a-f]{10}"
    r"|(?:roof|wet)\|[0-9a-f]{10}"
    r"|underground\|(?:slab|slope|step|edge|shelf|wall|yard_wall|deck_step)\|[0-9a-f]{10}"
    rf"|{_EXTENDED_GROUP_PATTERN})$"
)
MAX_LINKED_ITEMS: Final = 200
MAX_SUGGESTIONS: Final = 10

CadVorKindHint = Literal["masonry", "monolith"]
CadVorCoverageStatus = Literal["linked", "not_in_vor"]
# Почему строка предложена: совпала толщина, вид или слова материала.
CadVorSuggestReason = Literal["thickness", "kind", "material"]


class CadVorSheetColumnsRead(BaseModel):
    """Какие колонки распознаны на листе: роль -> номер колонки с единицы."""

    sheet: str
    header_row: int
    rows_count: int
    columns: dict[str, int]


class CadVorItemRead(BaseModel):
    """Строка ВОР; `quantity` - справочно."""

    id: UUID
    document_id: UUID
    row_no: int
    sheet: str
    code: str | None
    name: str
    unit: str | None
    quantity: float | None
    section: str | None
    thickness_hint_mm: int | None
    kind_hint: CadVorKindHint | None


class CadVorLostLinkRead(BaseModel):
    """Связь прежнего ВОР, которую на новый перенести нельзя: позицию выбирает человек."""

    group_key: str
    # Строка прежнего ВОР.
    item: CadVorItemRead
    # Такой позиции в новом ВОР нет; либо одинаковых позиций несколько и выбрать между ними нечем.
    reason: Literal["not_found", "ambiguous"]


class CadVorLinksCarryRead(BaseModel):
    """Что стало со связями прежнего ВОР при загрузке нового."""

    from_document_id: UUID
    carried: int
    lost: list[CadVorLostLinkRead]


class CadVorDocumentRead(BaseModel):
    id: UUID
    project_id: UUID
    file_name: str
    sha256: str
    size: int
    sheet_names: list[str]
    header_row: int
    columns: list[CadVorSheetColumnsRead]
    rows_count: int
    uploaded_by: UUID | None
    created_at: datetime
    # Только в ответе на загрузку; `None` - прежнего ВОР не было.
    links_carry: CadVorLinksCarryRead | None = None


class CadVorItemsRead(BaseModel):
    total: int
    items: list[CadVorItemRead]


class CadVorLinkRead(BaseModel):
    id: UUID
    group_key: str
    item: CadVorItemRead
    created_at: datetime


class CadVorFromRevisionWrite(BaseModel):
    """ВОР из документов проекта: ревизия книги .xlsx, которую нужно разобрать."""

    revision_id: UUID


class CadVorLinksWrite(BaseModel):
    """Полный набор строк ВОР группы: прежние связи группы заменяются."""

    vor_item_ids: list[UUID] = Field(default_factory=list, max_length=MAX_LINKED_ITEMS)


class CadVorSuggestionRead(BaseModel):
    """Строка-кандидат для группы: подсказка, связь ставит человек."""

    item: CadVorItemRead
    score: int
    reasons: list[CadVorSuggestReason]


class CadVorCoverageGroupRead(BaseModel):
    """Группа итогов листа и связанные с ней строки ВОР."""

    group_key: str
    kind: CadConstructionKind
    element: CadGroupElement = "construction"
    thickness_mm: float
    material: CadMaterial | None
    status: CadVorCoverageStatus
    # Справочно: количества ВОР с количествами CAD не сравниваются.
    items: list[CadVorItemRead]


class CadVorCoverageRead(BaseModel):
    """Сверка листа с ВОР: что из конструкций листа в ВОР не вошло."""

    job_id: UUID
    page_index: int
    view: int
    # ВОР загружен? Нет - подсвечивать нечего: `not_in_vor_keys` и `thickness_not_in_vor` пусты.
    has_vor: bool
    groups: list[CadVorCoverageGroupRead]
    # id конструкций (в итоги входят только со статусом ok), чья группа не связана со строкой ВОР.
    not_in_vor_keys: list[str]
    # Толщины, встречающиеся в наименованиях текущего ВОР, по возрастанию.
    vor_thicknesses: list[int]
    # group_key групп, чья толщина в ВОР не встречается ни разу: подсказка проверки номиналов.
    thickness_not_in_vor: list[str]
