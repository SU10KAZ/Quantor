"""Виды КР для сверки с АР: лист комплекта масок -> прочитанные и непрочитанные схемы (ADR-0074).

Непрочитанная схема не теряется: она остаётся видом с причиной и всем, что известно о её этаже и
секции, - иначе вместо неё за свой лист сошёл бы соседний.
"""

from __future__ import annotations

import dataclasses
import re
import uuid
from collections import defaultdict
from collections.abc import Iterable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Final

from app.contracts.cad_monolith import MonolithPageFile, MonolithPagesFile
from app.models import DocumentRevision, Job
from app.services import (
    axes_proof,
    cad_monolith_flags,
    cad_sheet_building,
    monolith_sheet_identity,
    plan_raster,
)
from app.services.cad_sheet_axes import SheetView
from app.services.monolith_compare import Concrete, concrete
from app.services.monolith_pairs import Dated, KrView

# Строка или скобка объекта: по ним лист вырезается из JSON тома без разбора всего тома.
_TOKEN: Final = re.compile(rb'"[^"\\]*(?:\\.[^"\\]*)*"|[{}]')
_KEY_END: Final = re.compile(rb"\s*:")


@dataclass(frozen=True, slots=True)
class KrVolume:
    """Опубликованный авторазбор одного тома КР: что о нём знает база."""

    revision: DocumentRevision
    job: Job
    sha256: str
    pages: tuple[int, ...]
    statuses: Mapping[int, str]
    masked: frozenset[int]
    planned: frozenset[int]


@dataclass(frozen=True, slots=True)
class SheetCaption:
    """Что паспорт говорит о листе КР: по нему узнаётся этаж листа, который движок не прочитал."""

    titles: tuple[str, ...] = ()
    ordinals: tuple[int, int] | None = None
    section: str | None = None


def each_page(raw: bytes) -> Iterator[MonolithPageFile]:
    """Листы `monolith_pages.json` по одному, без модели всего тома в памяти."""
    depth, start, inside = 0, 0, False
    for token in _TOKEN.finditer(raw):
        kind = token.group()
        if kind == b"{":
            depth += 1
            if inside and depth == 2:
                start = token.start()
        elif kind == b"}":
            depth -= 1
            if inside and depth == 1:
                yield MonolithPageFile.model_validate_json(raw[start : token.end()])
        elif depth == 1:
            inside = kind == b'"pages"' and _KEY_END.match(raw, token.end()) is not None


def _slim(view: SheetView) -> SheetView:
    """Вид без элементов и сведений для объёма: сверке от него нужны оси и толщины плит."""
    plan = view.plan.model_copy(update={"uprights": {}, "repeats": {}})
    return dataclasses.replace(view, plan=plan, elements=[], vertical_classes={})


def _check_size(view: SheetView, elements: Sequence[Concrete]) -> None:
    """Габарит вида до растра: битая вершина - это непрочитанный лист, а не расхождение."""
    rings = [ring for e in elements for polygon in e.polygons for ring in polygon if ring]
    if rings:
        plan_raster.check_size(
            min(min(ring[::2]) for ring in rings) * view.scale,
            min(min(ring[1::2]) for ring in rings) * view.scale,
            max(max(ring[::2]) for ring in rings) * view.scale,
            max(max(ring[1::2]) for ring in rings) * view.scale,
        )


def _page_views(
    volume: KrVolume,
    page: MonolithPageFile,
    lines: Sequence[axes_proof.Line] | None,
    dated: Dated | None,
    caption: SheetCaption,
) -> list[KrView]:
    """Виды одного листа: прочитанные - с осями и масками, остальные - с причиной."""
    excluded: dict[str, list[str]] = defaultdict(list)
    views, _total = cad_sheet_building._sheet_views(
        MonolithPagesFile(generator_version="", pages=[page]),
        set(volume.masked),
        volume.planned,
        excluded,
    )
    revision, name, plans = volume.revision, str(page.page), page.diagnostics.plan_views
    # Подпись и этажи вида известны движку и тогда, когда маски вида не читаются.
    known: dict[str, tuple[str | None, tuple[int, ...]]] = {
        name if item.roi is None else f"{name}.{item.roi}": (item.title, tuple(item.floors))
        for item in (plans.views if plans else ())
    }
    known |= {f"{name}.{r}": (title, ()) for r, title in (plans.unscaled if plans else {}).items()}
    unmasked = plans.without_masks if plans else []
    sole = len(known) + len(unmasked) <= 1

    def row(
        key: str, view: SheetView | None, why: Sequence[str], scheme: str | None = None
    ) -> KrView:
        title, floors = known.get(key, (scheme, ()))
        told = monolith_sheet_identity.identify(
            title,
            (*(unmasked if title is None else ()), page.sheet.title, *caption.titles),
            caption.ordinals,
            caption.section,
            sole=sole,
        )
        return KrView(
            key=f"{revision.id}:{key}",
            document_id=revision.document_id,
            revision_id=revision.id,
            filename=revision.source_filename,
            page=page.page,
            title=title or page.sheet.title,
            floors=floors or told.floors,
            levels_mm=() if view is None else tuple(view.plan.tops_mm),
            status=volume.statuses.get(page.page, "missing"),
            dated=None if view is None else dated,
            view=view,
            problem=None if view is not None else ". ".join(why),
            flagged=None if view is None else cad_monolith_flags.flagged(page, view, lines),
            warnings=() if view is None else tuple(why),
            hints=tuple(sorted({*floors, *told.hints})),
            sections=told.sections,
            special=None if floors else told.special,
        )

    result: list[KrView] = []
    for view in views:
        why = excluded.pop(view.key, [])
        try:
            solid = concrete(view.elements)
            _check_size(view, solid)
            slim = row(view.key, _slim(view), why)
            result.append(dataclasses.replace(slim, concrete=solid))
        except plan_raster.PlanSizeError as exc:
            result.append(row(view.key, None, [str(exc)]))
    # Причина листа целиком, когда виды на нём прочитаны, - замечание о части элементов, не вид.
    result += [
        row(key, None, why) for key, why in excluded.items() if why and ("." in key or not views)
    ]
    if views:
        # Схема без масок рядом с прочитанными - вид, которого в сверке нет.
        result += [
            row(f"{name}.0.{at}", None, [f"Схема «{title}» без масок"], title)
            for at, title in enumerate(unmasked, 1)
        ]
    return sorted(result, key=lambda view: [int(n) for n in re.findall(r"\d+", view.key[36:])])


def kr_views(
    volume: KrVolume,
    pages: Iterable[MonolithPageFile],
    lines: Mapping[int, Sequence[axes_proof.Line]],
    dates: Mapping[tuple[uuid.UUID, int], Dated],
    captions: Mapping[tuple[uuid.UUID, int], SheetCaption] | None = None,
) -> list[KrView]:
    """Виды тома КР по порядку листов. Состав листов не тот, что у задания, - `ValueError`."""
    found: dict[int, list[KrView]] = {}
    for page in pages:
        address = volume.revision.id, page.page
        if page.page in found:
            raise ValueError("Лист в комплекте масок записан дважды")
        found[page.page] = _page_views(
            volume,
            page,
            lines.get(page.page),
            dates.get(address),
            (captions or {}).get(address, SheetCaption()),
        )
    if tuple(sorted(found)) != volume.pages:
        raise ValueError("Изменился состав листов")
    return [view for number in sorted(found) for view in found[number]]
