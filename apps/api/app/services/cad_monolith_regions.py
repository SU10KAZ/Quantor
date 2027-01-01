"""Чтение контекста распознанных областей (`Region`) для фильтрации монолита КР (ADR-0008).

Модуль работает строго в режиме чтения таблиц `sheets` и `regions` (никогда не пишет в
`regions` и не смешивает их с `cad_monolith_sheets`). Координаты `Region.coords_norm` уже
нормализованы от левого верхнего угла визуальной страницы `[0, 1] x [0, 1]` — повторный
поворот к ним не применяется.
"""

from __future__ import annotations

import math
import re
import uuid
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Final, Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.cad_monolith import (
    MonolithDepthGroup,
    MonolithElementFile,
    MonolithPageFile,
    MonolithTotalFile,
)
from app.models.sheet import Region, Sheet
from app.services import cad_stairs

_EXCLUDE_BLOCK_TYPES: Final = frozenset({"stamp", "table"})
_LEGEND_BLOCK_TYPES: Final = frozenset({"text", "table"})

_OTHER_VIEW = re.compile(
    r"\b(?:разрез\w*|уз(?:ел|л\w*)|детал\w*|фасад\w*|сечени\w*|спецификац\w*|"
    r"таблиц\w*|ведомост\w*|аксонометр\w*|аксиометр\w*|изометр\w*)\b"
)
_PLAN_VIEW = re.compile(
    r"\b(?:план(?:а|ы)?\b|плановый\s+фрагмент\b|схем[ауы]\s+(?:расположения|вертикальн))"
)
_LEGEND_SUBJECT = re.compile(r"\b(?:легенд\w*|примечани\w*|условн\w*\s+обозначени\w*)")
_ACCOMPANYING_PLAN = re.compile(r"\b(?:и|также)\s+план\s+(?:плит|перекрыти|фундамент|стен|колон)")
_PLAN_OF_DETAILS = re.compile(r"\b(?:план|схема)(?:\s+расположения)?\s+(?:узл|сечени|разрез)")
_OTHER_SUBJECT = re.compile(
    r"\b(?:металлоконструкц|(?:стальн|металлическ)\w*\s+(?:конструкц|каркас|бал|колон|элемент)|"
    r"гидроизол|гидрогеолог|котлован|геологическ|геодезическ|генеральн\w*\s+план|"
    r"схема\s+нагрузок\s+на\b|схема\s+расположения\s+(?:участка|малых\s+архитектурных)|"
    r"схемой\s+пожарных\s+(?:секций|отсеков)|схемой\s+расположения\s+дома|"
    r"план\s+паркинга\b[^.]{0,100}машино-мест[^.]{0,100}маршрут\w*\s+движения)"
)
_NUMBERED_ZONES = re.compile(
    r"\b(?:зон|помещени)\w*\s*,?\s*(?:(?:пронумерованн\w*|обозначенн\w*)\s+)?"
    r"(?:(?:позиционными\s+)?(?:номерами|цифрами)\s+)?\(?\d+\s*[-–—]\s*\d+\b"
)
_STRUCTURAL_PLAN = re.compile(r"\b(?:плит[аыуе]|фундамент\w*|колонн\w*|несущ\w*|стен[аы]?)\b")
_LEGEND_KEYWORDS: Final[tuple[str, ...]] = (
    "условн",
    "обозначен",
    "примечан",
    "монолит",
    "бетон",
    "плит",
    "колон",
    "стен",
    "толщин",
    "t=",
    "h=",
    "в25",
    "b25",
    "в30",
    "b30",
)

_FALLBACK_IMAGE_MIN_AREA: Final = 0.15
_MAX_LEGEND_NOTES_PER_SHEET: Final = 6
_MAX_LEGEND_NOTE_LEN: Final = 400
_EXCLUDE_OVERLAP_THRESHOLD: Final = 0.5
_PLAN_PROTECT_OVERLAP_THRESHOLD: Final = 0.3


@dataclass(frozen=True, slots=True)
class SheetRegionContext:
    """Распознанные области листа для отсечения штампа/таблиц и подсказки ИИ."""

    page_number: int
    plan_regions_norm: list[list[float]]
    exclude_regions_norm: list[list[float]]
    legend_notes: list[str]
    # None: нет свидетельств для автоматического отбора (обработка всего листа).
    auto_plan: bool | None = None


def _validate_coords_norm(raw: object) -> list[float] | None:
    """Проверить нормализованную рамку `[x0, y0, x1, y1]` в `[0, 1]`."""
    if not isinstance(raw, list | tuple) or len(raw) != 4:
        return None
    values: list[float] = []
    for item in raw:
        if isinstance(item, bool) or not isinstance(item, int | float) or not math.isfinite(item):
            return None
        values.append(float(item))
    x0, y0, x1, y1 = values
    if not (0.0 <= x0 < x1 <= 1.0 and 0.0 <= y0 < y1 <= 1.0):
        return None
    return [x0, y0, x1, y1]


def _legacy_image_field(node: object, field: str) -> str:
    """В legacy поля вида бывают вложены в объекты и списки распознавания."""
    if isinstance(node, dict):
        value: object = node.get(field)
        if isinstance(value, str) and value.strip():
            return value.strip().lower()
        children: list[object] = [
            child
            for key, child in node.items()
            if isinstance(key, str)
            and not any(marker in key.lower() for marker in ("stamp", "штамп", "crop_url"))
        ]
    elif isinstance(node, list):
        children = node
    else:
        return ""
    for child in children:
        if result := _legacy_image_field(child, field):
            return result
    return ""


type _ImageKind = Literal["plan", "legend_plan", "key_plan", "off_topic", "other", "unknown"]


def _classify_image(region: Region) -> _ImageKind:
    # Штамп повторяется в каждом crop. Его «План» ничего не говорит о виде
    # конкретного фрагмента, но профильный лист КМ нельзя принять за лист монолита.
    md = (region.raw_content_md or "").replace("\x00", "").replace("**", "").lower()
    title = re.search(r"наименование листа:\s*([^|\n]+)", md)
    if title and _OTHER_SUBJECT.search(title[1]):
        return "off_topic"

    body = "\n".join(line for line in md.splitlines() if not line.lstrip().startswith(">"))
    metadata = region.legacy_metadata or {}
    header = re.search(r"(?:^|\|)\s*type:\s*([^|\n]+)", body, re.MULTILINE)
    view_type = header[1].strip() if header else _legacy_image_field(metadata, "type")

    # Summary описывает сам crop; Entities и Verification могут ссылаться на
    # соседние виды. Для старого краткого формата описанием служит простой текст.
    caption = re.search(r"^(?:summary|description):\s*(.+)", body, re.MULTILINE)
    subject = body[header.end() :] if header else body
    if caption:
        subject = caption[1]
    elif not subject.strip():
        for field in ("summary", "title", "description"):
            if value := _legacy_image_field(metadata, field):
                subject = value
                break
    lead = re.split(r"[.!?](?:\s|$)|\n", subject, maxsplit=1)[0]
    if _OTHER_SUBJECT.search(lead) or _OTHER_SUBJECT.search(view_type):
        return "off_topic"
    if _OTHER_VIEW.search(view_type):
        return "other"
    legend = _LEGEND_SUBJECT.search(subject)
    first_plan = _PLAN_VIEW.search(subject)
    legend_first = legend is not None and (
        first_plan is None or legend.start() < first_plan.start()
    )
    for sentence in re.split(r"[.!?](?:\s|$)|\n", subject):
        plan = _PLAN_VIEW.search(sentence)
        other = _OTHER_VIEW.search(sentence)
        if _OTHER_SUBJECT.search(sentence) or _PLAN_OF_DETAILS.search(sentence):
            return "other"
        if (
            other
            and (not plan or other.start() < plan.start())
            and not _ACCOMPANYING_PLAN.search(sentence)
        ):
            return "other"
        if plan:
            # Схема захваток тоже бывает подписана «План». Номера осей и
            # штриховка самой плиты не доказывают, что это обзорная схема.
            if (
                not legend_first
                and _NUMBERED_ZONES.search(subject)
                and ("штрих" in subject or "выделен" in subject)
                and not _STRUCTURAL_PLAN.search(subject)
            ):
                return "key_plan"
            return "legend_plan" if legend_first else "plan"
    if _PLAN_VIEW.search(view_type):
        return "legend_plan" if legend_first else "plan"
    return "unknown"


def _clean_legend_snippet(raw: str) -> str:
    cleaned = " ".join(raw.replace("\x00", " ").split())
    return cleaned[:_MAX_LEGEND_NOTE_LEN].strip()


def _box_area(box: Sequence[float]) -> float:
    return max(0.0, box[2] - box[0]) * max(0.0, box[3] - box[1])


def _intersection_area(a: Sequence[float], b: Sequence[float]) -> float:
    inter_w = max(0.0, min(a[2], b[2]) - max(a[0], b[0]))
    inter_h = max(0.0, min(a[3], b[3]) - max(a[1], b[1]))
    return inter_w * inter_h


def _boxes_intersect(a: Sequence[float], b: Sequence[float]) -> bool:
    return min(a[2], b[2]) >= max(a[0], b[0]) and min(a[3], b[3]) >= max(a[1], b[1])


def classify_sheet_regions(page_number: int, regions: Sequence[Region]) -> SheetRegionContext:
    """Классифицировать распознанные `Region` одного листа в рамки плана, исключения и легенду."""
    plan_regions: list[list[float]] = []
    exclude_regions: list[list[float]] = []
    legend_notes: list[str] = []
    seen_notes: set[str] = set()
    fallback_images: list[tuple[float, list[float]]] = []
    legend_plans: list[list[float]] = []
    key_plans: list[list[float]] = []
    largest_off_topic = 0.0

    for region in regions:
        block_type = (region.block_type or "").strip().lower()
        coords = _validate_coords_norm(region.coords_norm)

        if block_type in _EXCLUDE_BLOCK_TYPES and coords is not None:
            exclude_regions.append(coords)

        if block_type == "image" and coords is not None:
            kind = _classify_image(region)
            if kind in ("other", "off_topic"):
                exclude_regions.append(coords)
                if kind == "off_topic":
                    largest_off_topic = max(largest_off_topic, _box_area(coords))
            elif kind == "legend_plan":
                legend_plans.append(coords)
            elif kind == "key_plan":
                key_plans.append(coords)
            elif kind == "plan":
                plan_regions.append(coords)
            else:
                area = _box_area(coords)
                if area >= _FALLBACK_IMAGE_MIN_AREA:
                    fallback_images.append((area, coords))

        if (
            block_type in _LEGEND_BLOCK_TYPES
            and block_type != "stamp"
            and isinstance(region.raw_content_md, str)
            and len(legend_notes) < _MAX_LEGEND_NOTES_PER_SHEET
        ):
            lowered_md = region.raw_content_md.replace("\x00", " ").lower()
            if any(word in lowered_md for word in _LEGEND_KEYWORDS):
                snippet = _clean_legend_snippet(region.raw_content_md)
                if snippet and snippet not in seen_notes:
                    seen_notes.add(snippet)
                    legend_notes.append(snippet)

    # План внутри блока примечаний — ключ к разрезам, если на листе есть
    # более крупный непрофильный вид. Одна лишь площадь ROI ничего не решает.
    for coords in legend_plans:
        if _box_area(coords) < largest_off_topic:
            exclude_regions.append(coords)
        else:
            plan_regions.append(coords)

    if plan_regions:
        exclude_regions.extend(key_plans)
    else:
        plan_regions.extend(key_plans)

    # Крупная неописанная картинка остаётся запасной ROI ручного запуска,
    # но её площадь сама по себе не подтверждает план для авторежима.
    auto_plan = bool(plan_regions) if regions else None
    if not plan_regions and fallback_images:
        _, largest_coords = max(fallback_images, key=lambda item: item[0])
        plan_regions.append(largest_coords)

    return SheetRegionContext(
        page_number=page_number,
        plan_regions_norm=plan_regions,
        exclude_regions_norm=exclude_regions,
        legend_notes=legend_notes,
        auto_plan=auto_plan,
    )


def select_monolith_plan_pages(
    contexts: Mapping[int, SheetRegionContext], requested: list[int] | None
) -> list[int] | None:
    """Явный выбор (1-based) не менять. Для авторежима нужны контексты всех листов.

    None — прежний запуск без ограничения; [] — ничего не запускать. Листы без
    Region остаются в выборке без ROI, даже если соседний лист распознан.
    """
    if requested is not None or not any(ctx.auto_plan is not None for ctx in contexts.values()):
        return requested
    return sorted(page for page, ctx in contexts.items() if ctx.auto_plan is not False)


async def load_revision_region_contexts(
    session: AsyncSession,
    *,
    revision_id: uuid.UUID,
    pages: Sequence[int] | None = None,
) -> dict[int, SheetRegionContext]:
    """Загрузить контекст распознанных `Region` по ревизии (read-only).

    Номера страниц в аргументе `pages` и ключах возвращаемого словаря — 1-based
    (`Sheet.page_index + 1`), как в `cad_monolith`.
    """
    sheet_stmt = select(Sheet).where(Sheet.revision_id == revision_id)
    if pages is not None:
        zero_based = sorted({int(p) - 1 for p in pages if int(p) >= 1})
        if not zero_based:
            return {}
        sheet_stmt = sheet_stmt.where(Sheet.page_index.in_(zero_based))
    sheet_stmt = sheet_stmt.order_by(Sheet.page_index.asc())
    sheets = list((await session.scalars(sheet_stmt)).all())
    if not sheets:
        return {}

    sheet_ids = [sheet.id for sheet in sheets]
    region_stmt = (
        select(Region)
        .where(Region.sheet_id.in_(sheet_ids))
        .order_by(Region.ordinal.asc().nullslast(), Region.id.asc())
    )
    regions = list((await session.scalars(region_stmt)).all())
    by_sheet: dict[uuid.UUID, list[Region]] = {sheet.id: [] for sheet in sheets}
    for region in regions:
        by_sheet.setdefault(region.sheet_id, []).append(region)

    contexts: dict[int, SheetRegionContext] = {}
    for sheet in sheets:
        page_number = int(sheet.page_index) + 1
        contexts[page_number] = classify_sheet_regions(page_number, by_sheet.get(sheet.id, ()))

    return contexts


def normalize_point_from_mediabox(
    x: float,
    y: float,
    page_size_pt: Sequence[float],
    rotation: int,
) -> tuple[float, float]:
    """Перевести точку `(x, y)` из MediaBox (`polygons_pt`) в `[0, 1] x [0, 1]`.

    Строго согласовано с `normalizeMonolithPoint` (`apps/web/src/lib/cad/monolith-painter.ts`)
    и обратно к `denormalize_bbox_to_mediabox` (`monolith_ai_review.py`):
    - `rot == 0`: `(x / W, y / H)`
    - `rot == 90`: `((W - y) / W, x / H)`
    - `rot == 180`: `((W - x) / W, (H - y) / H)`
    - `rot == 270`: `(y / W, (H - x) / H)`
    """
    if len(page_size_pt) != 2:
        raise ValueError("page_size_pt должен содержать 2 числа [W, H]")
    width, height = float(page_size_pt[0]), float(page_size_pt[1])
    px, py = float(x), float(y)
    if not all(math.isfinite(val) for val in (px, py, width, height)):
        raise ValueError("координаты и размеры страницы должны быть конечными числами")
    if width <= 0.0 or height <= 0.0:
        raise ValueError("размеры страницы должны быть положительными")
    rot = int(rotation) % 360
    if rot == 0:
        return px / width, py / height
    if rot == 90:
        return (width - py) / width, px / height
    if rot == 180:
        return (width - px) / width, (height - py) / height
    if rot == 270:
        return py / width, (height - px) / height
    raise ValueError(f"неподдерживаемый поворот страницы: {rotation}")


def _element_bbox_norm(
    element: MonolithElementFile,
    page_size_pt: Sequence[float],
    rotation: int,
) -> list[float] | None:
    min_u = math.inf
    min_v = math.inf
    max_u = -math.inf
    max_v = -math.inf
    found = False
    for polygon in element.polygons_pt:
        for ring in polygon:
            for pt in ring:
                if len(pt) < 2:
                    continue
                x_val, y_val = pt[0], pt[1]
                if not (math.isfinite(x_val) and math.isfinite(y_val)):
                    continue
                u, v = normalize_point_from_mediabox(x_val, y_val, page_size_pt, rotation)
                if u < min_u:
                    min_u = u
                if v < min_v:
                    min_v = v
                if u > max_u:
                    max_u = u
                if v > max_v:
                    max_v = v
                found = True
    if not found:
        return None
    return [min_u, min_v, max_u, max_v]


def _recompute_totals(elements: Sequence[MonolithElementFile]) -> dict[str, MonolithTotalFile]:
    counts: dict[str, int] = {}
    areas: dict[str, float] = {}
    has_area: set[str] = set()
    for el in elements:
        cls = el.element_class
        counts[cls] = counts.get(cls, 0) + 1
        if el.area_m2 is not None and math.isfinite(el.area_m2):
            areas[cls] = areas.get(cls, 0.0) + float(el.area_m2)
            has_area.add(cls)
    return {
        cls: MonolithTotalFile(
            n=counts[cls],
            area_m2=round(areas[cls], 3) if cls in has_area else None,
        )
        for cls in sorted(counts)
    }


def filter_page_elements_by_regions(
    page_item: MonolithPageFile,
    ctx: SheetRegionContext | None,
    *,
    plan_pad: float = 0.02,
) -> tuple[MonolithPageFile, int]:
    """Отфильтровать элементы страницы по распознанным рамкам плана и исключений.

    Возвращает `(страница, число отброшенных элементов)`. При отсутствии контекста или
    невалидной геометрии страницы работает как безопасный fallback `(page_item, 0)`.
    """
    if ctx is None or (not ctx.plan_regions_norm and not ctx.exclude_regions_norm):
        return page_item, 0
    size = page_item.diagnostics.page_size_pt
    if len(size) != 2:
        return page_item, 0
    width, height = float(size[0]), float(size[1])
    if not (math.isfinite(width) and math.isfinite(height)) or width <= 0.0 or height <= 0.0:
        return page_item, 0
    rot = int(page_item.diagnostics.rotation) % 360
    if rot not in (0, 90, 180, 270):
        return page_item, 0

    pad = max(0.0, float(plan_pad))
    padded_plans = [
        [
            max(0.0, box[0] - pad),
            max(0.0, box[1] - pad),
            min(1.0, box[2] + pad),
            min(1.0, box[3] + pad),
        ]
        for box in ctx.plan_regions_norm
    ]

    kept: list[MonolithElementFile] = []
    removed = 0
    for element in page_item.elements:
        if not element.polygons_pt:
            kept.append(element)
            continue
        el_box = _element_bbox_norm(element, size, rot)
        if el_box is None:
            kept.append(element)
            continue

        center_u = (el_box[0] + el_box[2]) / 2.0
        center_v = (el_box[1] + el_box[3]) / 2.0
        el_area = _box_area(el_box)

        if ctx.plan_regions_norm:
            if el_area > 0.0:
                plan_overlap_ratio = min(
                    1.0,
                    sum(_intersection_area(el_box, pbox) for pbox in ctx.plan_regions_norm)
                    / el_area,
                )
            else:
                plan_overlap_ratio = (
                    1.0
                    if any(
                        pbox[0] <= center_u <= pbox[2] and pbox[1] <= center_v <= pbox[3]
                        for pbox in ctx.plan_regions_norm
                    )
                    else 0.0
                )
        else:
            plan_overlap_ratio = 0.0

        excluded = False
        for ex_box in ctx.exclude_regions_norm:
            center_in_ex = ex_box[0] <= center_u <= ex_box[2] and ex_box[1] <= center_v <= ex_box[3]
            area_in_ex = (_intersection_area(el_box, ex_box) / el_area) if el_area > 0.0 else 0.0
            if center_in_ex or area_in_ex > _EXCLUDE_OVERLAP_THRESHOLD:
                excluded = True
                break

        if excluded and plan_overlap_ratio < _PLAN_PROTECT_OVERLAP_THRESHOLD:
            removed += 1
            continue

        if padded_plans and not any(_boxes_intersect(el_box, pbox) for pbox in padded_plans):
            removed += 1
            continue

        kept.append(element)

    if removed == 0:
        return page_item, 0

    updated = page_item.model_copy(
        update={
            "elements": kept,
            "totals": _recompute_totals(kept),
        }
    )
    return updated, removed


_PLATES = frozenset({"slab", "foundation"})
_UPRIGHTS = frozenset({"column", "pillar", "core", "wall", "vertical", "core_candidate"})


def _slab_frame_notes(page: MonolithPageFile) -> list[str]:
    evidence = page.diagnostics.slab_frames
    roi = page.diagnostics.directed_roi
    if not evidence or not roi or page.sheet.kind != "horizontal":
        return []
    view = f"{page.page}.{roi}"
    owners = {
        e.id: e.element_class
        for e in page.elements
        if e.details.get("view") == view
        and (e.element_class == "slab" or e.details.get("reason") == "adjacent_fill")
    }
    bound = [f for f in evidence.frames if f.element_id in owners]
    notes = []
    missing = evidence.unmatched + len(evidence.frames) - len(bound)
    if missing:
        notes.append(f"Вид {view}: не удалось привязать марок толщины: {missing}")
    if not bound:
        return notes

    def levels(values: set[int]) -> str:
        return "; ".join(f"{z / 1000:+.3f}".replace(".", ",") for z in sorted(values)[:8])

    tops = {f.top_mm for f in bound}
    title = set(evidence.title_levels_mm)
    thicknesses = {f.thickness_mm for f in bound}
    pairs = sorted({(f.top_mm, f.thickness_mm) for f in bound})
    sizes = "; ".join(f"{levels({z})} м / {t} мм" for z, t in pairs[:8])
    notes.append(f"Вид {view}: марки на плане (верх / толщина) — {sizes}")
    if not title:
        notes.append("Не найдена отметка верха плиты в заголовке вида")
    elif title != tops:
        notes.append(f"Проверьте отметки: в заголовке {levels(title)} м, в марках {levels(tops)} м")
    if len(thicknesses) > 1 or len(tops) > 1:
        notes.append("Несколько отметок или толщин: проверьте границы зон и капителей")
    if any(f.element_id and owners[f.element_id] == "review" for f in bound):
        notes.append("Марки плиты на спорной заливке: эта часть не включена в 3D")
    return notes


def _depth_disagreements(groups: list[MonolithDepthGroup]) -> list[str]:
    """Сравниваем только явно подписанные строки разных колонок, без назначения Z."""
    by_floor: dict[int, list[tuple[int, int, int]]] = defaultdict(list)
    positions = Counter(r.bounds_pt for g in groups for r in g.rows)
    captions = Counter(b for g in groups for r in g.rows for _, b in r.labels)
    for i, group in enumerate(groups, 1):
        labels = Counter(n for row in group.rows for n, _ in row.labels)
        for row in group.rows:
            if len(row.labels) != 1 or positions[row.bounds_pt] != 1:
                continue
            number, bounds = row.labels[0]
            if 1 <= number <= 999 and labels[number] == 1 and captions[bounds] == 1:
                by_floor[number].append((row.top_mm, i, group.thickness_mm))
    notes = []
    if any(count > 1 for count in captions.values()):
        notes.append("Одна подпись этажа относится к нескольким строкам. Сверьте марки на PDF")
    for number, observations in sorted(by_floor.items()):
        low, high = min(observations), max(observations)
        if low[0] == high[0]:
            continue
        examples = "; ".join(
            f"марка №{i}: {depth} мм / {top / 1000:+.3f} м".replace(".", ",")
            for top, i, depth in (low, high)
        )
        notes.append(f"{number} этаж: разные отметки в подписях ({examples}). Сверьте зоны на PDF")
    return notes


_VIEW_REASONS = {
    "overlapping_views": "пересекаются рамки планов",
    "missing_axis_line": "не все оси подтверждены линиями",
    "loose_axis_marks": "у части марок осей нет своей линии, засечки масштаб не подтвердили",
    "unassigned_grid": "линии осей найдены, принадлежность сетки корпусу не установлена",
    "unverified_line_plan": "не удалось повторно проверить линейный план",
    "composite_axis_marks": "составные марки осей: проверьте направления и группы сеток",
    "unconfirmed_scale": "недостаточно размеров для проверки масштаба",
    "ambiguous_scale": "есть несколько несовместимых масштабов",
    "direction_mismatch": "масштабы по X и Y не совпадают",
    "held_out_failure": "масштаб не прошёл независимую проверку по второй цепочке",
    "printed_scale_veto": "надпись масштаба противоречит размерным цепочкам",
    "no_span_candidates": "нет независимых пролётов по X и Y",
    "insufficient_controls": "недостаточно независимых размерных подписей",
    "shared_grid_dimensions": "одни размеры относятся к нескольким сеткам",
    "service_dimension": "масштаб не подтверждён без подписей из исключённых областей",
    "unlinked_dimension": "не удалось однозначно связать размер с подписью",
    "reused_dimension": "подпись использована у нескольких размеров",
    "scale_conflict": "размеры противоречат масштабу",
    "incompatible_scales": "разные масштабы общей конструкции",
    "incomplete_layers": "неполные слои конструкций",
    "no_view_masks": "нет масок по локальным сеткам",
    "missing_slab": "край плиты не замкнут",
    "missing_vertical": "вертикальные конструкции не выделены",
    "untitled_view": "не прочитан заголовок вида",
    "ambiguous_legend": "неоднозначные образцы заливки в легенде",
    "ambiguous_roof": "не разделены план покрытия и схема парапетов",
    "missing_legend": "нет образца заливки вертикальных конструкций",
    "multiple_directed_views": "несколько видов без прямоугольной сетки",
    "unsupported_graphics": "не удалось проверить векторные заливки",
    "raster_budget": "слишком большое растровое изображение",
    "raster_run_budget": "слишком много разрывов заливки в строках растра",
    "raster_component_budget": "слишком много отдельных фрагментов заливки и штрихов",
    "raster_rect_budget": "слишком сложные границы растровых контуров",
    "raster_review_budget": "слишком много спорных участков на растре",
    "weak_hatch": "штриховка вертикалей не подтверждена образцом легенды",
}


# Запасные причины: код отказа в _VIEW_REASONS ещё не описан.
_NO_SCALE_REASON: Final = "подтверждений масштаба недостаточно"
_NO_VIEW_REASON: Final = "не подтверждены контуры видов"
_UNREAD_VIEW_REASON: Final = "вид не прочитан"
_SCALE_RECHECK_NOTE: Final = "Масштаб не подтверждён при повторной проверке"
_OFF_GRID_NOTE: Final = "Вне сетки корпуса"
_TRUNCATED_REVIEW_NOTE: Final = "Список спорных участков неполный"
_CAPITAL_NOTE: Final = "Капители прочитаны не полностью"
_MIXED_HATCH_NOTE: Final = "Два шага штриховки на листе"
_LOOSE_MARKS_NOTE: Final = "Марки осей без своей линии"
_MARKER_NOTE: Final = "Проверьте марки осей"
_MULTI_BUILDING_NOTE: Final = "На виде марки нескольких корпусов"
VIEW_AXES_NOTE: Final = "Проверьте оси отдельных видов"
_PERIMETER_NOTE: Final = "Не найден устойчивый замкнутый периметр плиты"
_OPENINGS_NOTE: Final = "Проверьте возможные проёмы: показаны отдельно, из плиты не вычтены"
_NO_VIEW_NOTE: Final = "Вид не построен"
_NOTE_ITEMS: Final = 10


def _one_of(texts: Iterable[str]) -> str:
    return "(?:" + "|".join(re.escape(text) for text in texts) + ")"


_PLACE: Final = r"вид \d+\.\d+"
_MORE: Final = r"(?: и ещё \d+)?"
# Замечания движка к маркам (axis_markers.py): иной текст после места — слова человека.
_MARKER_WARNING: Final = (
    r"\S+: (?:повтор подписи, выбран ряд у края плана|разные центры одноимённых марок"
    r"|вынос без подтверждающей линии, марка исключена"
    r"|линия и центр расходятся на \d+\.\d+ pt)"
)
# Пометки, которые check_plan_masks вычисляет заново при каждом разборе: начало и точная форма
# остатка. Совпавшая целиком строка при повторной публикации не переносится; дописанное
# человеком пояснение делает её его заметкой.
_RECOMPUTED_FORMS: Final = {
    _SCALE_RECHECK_NOTE: rf": {_one_of([*_VIEW_REASONS.values(), _NO_SCALE_REASON])}"
    r"\. Оставлена прежняя маска",
    _OFF_GRID_NOTE: r": \d+, в сборку не включены",
    _TRUNCATED_REVIEW_NOTE: rf": {_PLACE}\. Сверьте контур плиты с исходным PDF",
    _CAPITAL_NOTE: rf": {_PLACE}\. Сверьте подписи «h=…» с исходным PDF",
    _MIXED_HATCH_NOTE: ": проверьте, где стены, а где зоны плиты",
    _LOOSE_MARKS_NOTE: rf": {_PLACE}: \S+(?:, \S+)*{_MORE}\. В сетку не вошли",
    _MARKER_NOTE: rf": {_PLACE}: {_MARKER_WARNING}(?:, {_MARKER_WARNING})*{_MORE}",
    _MULTI_BUILDING_NOTE: rf": {_PLACE}\. Проверьте, чьи оси вошли в сетку",
    VIEW_AXES_NOTE: "",
    _PERIMETER_NOTE: "",
    _OPENINGS_NOTE: "",
    _NO_VIEW_NOTE: rf": {_one_of([*_VIEW_REASONS.values(), _NO_VIEW_REASON])}",
}
RECOMPUTED_NOTE_PREFIXES: Final = tuple(_RECOMPUTED_FORMS)
_REASONS: Final = _one_of([*_VIEW_REASONS.values(), _UNREAD_VIEW_REASON])
_RECOMPUTED_NOTE: Final = re.compile(
    "|".join(
        [
            *(re.escape(head) + tail for head, tail in _RECOMPUTED_FORMS.items()),
            r"Вид \d+\.\d+: не найден(?:а плита|ы вертикали)",
            rf"Вид \d+\.\d+ не построен: {_REASONS}(?:, {_REASONS})*\. Остальные планы готовы",
        ]
    )
)


def is_recomputed_note(note: str) -> bool:
    """Пометка прошлого разбора: новый разбор поставит её сам, если причина осталась."""
    return _RECOMPUTED_NOTE.fullmatch(note) is not None


def _listed(items: list[str]) -> str:
    """Первые записи перечня и число остальных: подписей на листе бывают сотни."""
    shown = ", ".join(items[:_NOTE_ITEMS])
    return f"{shown} и ещё {len(items) - _NOTE_ITEMS}" if len(items) > _NOTE_ITEMS else shown


def _grid_notes(page: MonolithPageFile) -> list[str]:
    """Чего не хватает сеткам видов: марки без линий, повторы подписей, чужие корпуса."""
    notes = []
    for view in page.diagnostics.region_candidates:
        place = f"вид {page.page}.{view.roi}"
        if view.mark_grid and view.mark_grid.loose_marks:
            loose = _listed(view.mark_grid.loose_marks)
            notes.append(f"{_LOOSE_MARKS_NOTE}: {place}: {loose}. В сетку не вошли")
        if view.marker_warnings:
            notes.append(f"{_MARKER_NOTE}: {place}: {_listed(view.marker_warnings)}")
        if view.multi_building and len(view.building_axes) < 2:
            notes.append(f"{_MULTI_BUILDING_NOTE}: {place}. Проверьте, чьи оси вошли в сетку")
    return notes


def check_plan_masks(
    page: MonolithPageFile, ctx: SheetRegionContext | None
) -> tuple[bool, list[str]]:
    """Пометить однозначные виды для схемы листа. Не менять геометрию PDF и Region."""
    notes: list[str] = []
    plans = ctx.plan_regions_norm if ctx else []
    if rejected := page.diagnostics.protected_scale_rejection:
        cause = _VIEW_REASONS.get(rejected, _NO_SCALE_REASON)
        notes.append(f"{_SCALE_RECHECK_NOTE}: {cause}. Оставлена прежняя маска")
    if page.status == "error":
        notes.append("Ошибка разбора листа. Проверьте исходную страницу PDF")
    elif page.status == "no_plan":
        notes.append("Не удалось выделить однозначный план по осям")
    warning = {
        "no_hatch_consensus": "Другие листы не подтвердили общий стиль штриховки",
        "check_plan_fill": "Контур по заливке: проверьте плиту, вырезы и полноту вертикалей",
        "incomplete_plan_fill": "Заливка не подтверждает полный план плиты и вертикалей",
        "roof_floor_conflict": "Конфликт названий: кровля и этаж. Уточните назначение плиты",
        "weak_hatch": "Штриховка листа не соответствует другим планам",
        "fragment_plan": "Фрагмент плана: проверьте границы, стыки, проёмы и соседние захватки",
        "unstable_perimeter": _PERIMETER_NOTE,
        "contact_perimeter": "Проверьте периметр плиты по контакту линий и опирание вертикалей",
        "labelled_plates": "Плиты найдены по подписям толщины: проверьте края и части без подписи",
        "supported_perimeter": "Край плиты подтверждён соседними листами: проверьте его разрывы",
        "underlay_perimeter": "Проверьте периметр плиты: короткий участок взят с подложки",
        "slab_holes_conflict": "Плита не построена: вырезы противоречат её контуру",
        "mixed_hatch_step": "Редкая штриховка отдана на проверку: стена или зона плиты",
        "unscoped_depth": "Проверьте привязку марки толщины за пределами плиты",
        "ambiguous_plan_title": "Не удалось согласовать заголовок линейного плана со штампом",
    }.get(page.diagnostics.line_warning or "")
    if warning:
        notes.append(warning)
    if any(e.details.get("perimeter") == "medium_pen" for e in page.elements):
        notes.append("Край плиты начерчен средней линией, толстой обведены только стены: проверьте")
    if page.diagnostics.opening_review_failed:
        notes.append("Не удалось проверить дополнительные знаки проёмов на плане")
    if cad_stairs.unpaired_opening_reviews(page.diagnostics):
        notes.append(_OPENINGS_NOTE)
    for roi_key, profile in page.diagnostics.view_profiles.items():
        if profile.review_truncated:
            notes.append(
                f"{_TRUNCATED_REVIEW_NOTE}: вид {page.page}.{roi_key}. "
                "Сверьте контур плиты с исходным PDF"
            )
        if profile.capital_note:
            notes.append(
                f"{_CAPITAL_NOTE}: вид {page.page}.{roi_key}. Сверьте подписи «h=…» с исходным PDF"
            )
    if page.diagnostics.line_warning != "mixed_hatch_step" and (
        page.diagnostics.mixed_hatch_step
        or any(profile.mixed_hatch_step for profile in page.diagnostics.view_profiles.values())
    ):
        notes.append(f"{_MIXED_HATCH_NOTE}: проверьте, где стены, а где зоны плиты")
    notes.extend(_grid_notes(page))
    if page.diagnostics.view_fallback:
        reason = _VIEW_REASONS.get(
            page.diagnostics.view_fallback.partition(":")[0], _NO_VIEW_REASON
        )
        failed_roi = page.diagnostics.raster_limit_roi
        if failed_roi and page.diagnostics.view_fallback.startswith("raster_"):
            status = "использован разбор целого листа" if page.elements else "обводка не построена"
            notes.append(
                f"Вид {page.page}.{failed_roi}: {reason}; {status}. "
                "Сверьте контуры и узкие вырезы с исходным PDF"
            )
        else:
            status = "Использован разбор целого листа" if page.elements else _NO_VIEW_NOTE
            notes.append(f"{status}: {reason}")
    for roi_key, why in page.diagnostics.view_skipped.items():
        known = [_VIEW_REASONS[k] for k in why.replace(":", ",").split(",") if k in _VIEW_REASONS]
        reason = ", ".join(known) or _UNREAD_VIEW_REASON
        notes.append(f"Вид {page.page}.{roi_key} не построен: {reason}. Остальные планы готовы")
    if page.diagnostics.directed_roi is not None:
        notes.append(
            "Масштаб по размерам в двух направлениях. Проверьте границы фрагмента, "
            "стыки и проёмы до совмещения планов"
        )
    if any(e.details.get("reason") == "adjacent_fill" for e in page.elements):
        notes.append("Смежная заливка другого тона: проверьте границы плиты и перепад отметок")
    ev = page.diagnostics.plan_evidence
    if ev and ev.conflict:
        notes.append("Противоречивые отметки на плане или в таблице. Проверьте зоны плиты")
    elif ev and ev.section:
        notes.append(
            f"Верх плиты по сечениям листа ({len(ev.section.pairs_pt)} пар верх/низ) "
            f"и разрезу на стр. {ev.section.page} PDF. Проверьте корпус и этаж"
        )
    if any(e.details.get("roof_without_parapets") is True for e in page.elements):
        notes.append("Только плита покрытия. Схема парапетов исключена, парапеты не построены")
    if any("key_corner_cells" in e.details for e in page.elements):
        notes.append("Проверьте край плиты в углу рамки схемы захваток: он совпал с линией PDF")
    if any(e.details.get("verified_hatch") is True for e in page.elements):
        notes.append("Повреждён светлый фон. Вертикали проверены по штриховке; проверьте перепады")
    if any(e.details.get("legend_conflict") is True for e in page.elements):
        notes.append(
            "Цвет и штриховка указывают на разные образцы. Характеристики бетона не заданы"
        )
    conflicts = [e.id for e in page.elements if e.details.get("vertical_overlap") is True]
    if conflicts:
        notes.append("Пересечение вертикалей со ступенями: " + ", ".join(conflicts[:10]))
    outside = sum(e.details.get("outside") is True for e in page.elements)
    if outside:
        notes.append(f"Проверьте вертикали за краем плиты: {outside}")
    off_grid = sum(e.outside_grid and e.element_class in _UPRIGHTS for e in page.elements)
    if off_grid:
        notes.append(f"{_OFF_GRID_NOTE}: {off_grid}, в сборку не включены")
    if (
        not plans
        and page.sheet.mode == "vector_hatch"
        and page.diagnostics.view_scales
        and len(page.diagnostics.region_candidates) == 1
    ):
        plans = [page.diagnostics.region_candidates[0].bounds_norm]
    if not plans:
        notes.append("Обработка целого листа: проверьте границы плана")
    views = page.diagnostics.region_candidates
    for view in views:
        if not view.axes:
            notes.append(f"Вид {page.page}.{view.roi}: нет сетки осей")
    if len(views) > 1 or any(len(view.building_axes) > 1 for view in views):
        notes.append("Несколько видов или сеток: проверьте масштаб каждой сетки отдельно")
    elif not page.scale or not page.scale.confirmed or not page.scale.mm_per_pt:
        notes.append("Масштаб не подтверждён")
    if not views and (not page.axes or not page.axes.x_pt or not page.axes.y_pt):
        notes.append("Нет полной сетки осей листа")
    if page.sheet.kind is None:
        notes.append("Тип плана не определён")
    size = page.diagnostics.page_size_pt
    rotation = page.diagnostics.rotation
    classes: dict[int, set[str]] = {i: set() for i in range(1, max(1, len(plans)) + 1)}
    skipped = 0
    for element in page.elements:
        element.details.pop("view", None)
        structural = element.element_class in _PLATES | _UPRIGHTS
        if not structural and "roi" not in element.details:
            continue
        if (
            len(size) != 2
            or min(size) <= 0
            or rotation not in (0, 90, 180, 270)
            or not element.polygons_pt
            or any(not part for part in element.polygons_pt)
            or any(
                len(ring) < 4 or ring[0] != ring[-1] or any(len(pt) != 2 for pt in ring)
                for part in element.polygons_pt
                for ring in part
            )
        ):
            skipped += int(structural)
            continue
        bounds = _element_bbox_norm(element, size, rotation)
        if bounds is None or _box_area(bounds) <= 0:
            skipped += int(structural)
            continue
        left, top, right, bottom = bounds
        matches = [
            i
            for i, (x0, y0, x1, y1) in enumerate(plans or [[0.0, 0.0, 1.0, 1.0]], 1)
            if x0 <= left and top >= y0 and right <= x1 and bottom <= y1
        ]
        if len(matches) != 1 or element.details.get("roi", matches[0]) != matches[0]:
            skipped += int(structural)
            continue
        (roi,) = matches
        element.details["view"] = f"{page.page}.{roi}"
        if structural:
            classes[roi].add(element.element_class)
    if skipped:
        notes.append(f"Не удалось однозначно включить в 3D контуров: {skipped}. Проверьте PDF")
    for roi, found in classes.items():
        label = f"Вид {page.page}.{roi}"
        if not found:
            notes.append(f"{label}: нет конструкций для 3D")
            continue
        if page.sheet.kind in ("combined", "horizontal", "foundation") and not found & _PLATES:
            notes.append(f"{label}: не найдена плита")
        if page.sheet.kind in ("combined", "vertical") and not found & _UPRIGHTS:
            notes.append(f"{label}: не найдены вертикали")
    notes.extend(_slab_frame_notes(page))
    if ev and ev.depth_groups and ev.conflict:
        disagreements = _depth_disagreements(ev.depth_groups)
        notes.extend(disagreements)
        for i, group in enumerate(ev.depth_groups, 1):
            tops = ", ".join(f"{m.top_mm / 1000:+.3f}" for m in group.nearby[:4])
            owner = ", ".join(group.owners[:4]) or "вне контура"
            x, y = group.bounds_pt[:2]
            number = f" №{i}" if disagreements else ""
            notes.append(
                f"Марка{number} ({x:.1f}; {y:.1f}) pt: {owner}, {group.thickness_mm} мм, "
                f"верх {tops or 'не подтверждён'}. Проверьте границы и отметки"
            )
    return any(classes.values()), notes
