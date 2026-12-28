"""Локальная проверка входа cad_mask_ifc.plan_masks. Ввод и отчёт — JSON."""

from __future__ import annotations

import argparse
import json
import math
import sys
from collections import Counter, defaultdict
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import NotRequired, TypedDict
from uuid import UUID, uuid5

from app.services.ifc_step import ifc_guid
from kr_ifc_audit_contacts import Check, Contacts, Prism
from shapely import Polygon
from shapely.errors import GEOSException
from shapely.validation import explain_validity

Point = tuple[float, float]
Part = list[list[Point]]
Summary = dict[str, dict[str, int]]


# Читаем только используемые поля CadSheetBuildingRead без зависимостей сервера.
class View(TypedDict):
    view: str
    title: str | None
    frame: str
    frame_note: str | None
    residual_mm: float
    common_axes: list[int]


class Slab(TypedDict):
    shape: str
    kind: str
    top_mm: int
    thickness_mm: int
    holes: int
    area_m2: float
    volume_m3: float
    repeated_m2: NotRequired[float | None]


class Vertical(TypedDict):
    id: str
    kind: str
    polygons_m: list[Part]
    height_mm: int
    counted_share: NotRequired[float | None]
    height_note: NotRequired[str | None]


class Floor(TypedDict):
    view: str
    frame: str
    floor: int | None
    top_mm: int
    slabs: list[Slab]
    verticals: str | None
    vertical_gaps: list[dict[str, object]]


class Model(TypedDict):
    revision_id: str
    job_id: str
    document_id: str
    source_sha256: str
    note: str
    reference: str | None
    residual_mm: float | None
    filename: str
    masks_sha256: str
    generator_version: str
    grid_release_id: str | None
    accepted: bool
    views_total: int
    views_seated: int
    views: list[View]
    floors: list[Floor]
    shapes_m: dict[str, list[Part]]
    verticals_m: dict[str, list[Vertical]]
    excluded: dict[str, list[str]]
    slabs_m3: float
    verticals_m3: float
    volume_gap_m3: float
    omitted_zones: dict[str, object]
    omitted_beams: dict[str, object]
    omitted_capitals: dict[str, object]


@dataclass
class Element:
    frame: str
    view: str
    floor: int | None
    storey_mm: int
    key: str
    kind: str
    slab: bool
    bottom_mm: int
    top_mm: int
    notes: dict[str, object]
    status: str = "ready"
    expected_global_id: str | None = None
    bounds_mm: tuple[float, float, float, float] | None = None


@dataclass
class Report:
    source: dict[str, object]
    summary: Summary
    views: list[dict[str, object]]
    vertical_gaps: list[dict[str, object]]
    omitted: dict[str, dict[str, object]]
    elements: list[Element]
    checks: list[Check]


def _reason(text: str) -> str:
    # Префиксы cad_sheet_building и cad_sheet_bodies. Вложенная причина может
    # упоминать другую конструкцию, например толщину плиты над колонной.
    prefixes = {
        "height": (
            "Высота стены",
            "Стена или колонна без подтверждённой высоты",
            "Высоту пачки",
        ),
        "elevation": ("Вид без отметки", "Плита пачки этажей со своей отметкой"),
        "edge": ("Край плиты не подтверждён", "Контур по краю плиты на проверке"),
        "thickness": ("Плита без подтверждённой толщины",),
        "repeat": ("Повтор:",),
        "scale": ("Масштаб вида",),
        "axes": (
            "Сетка здания:",
            "На виде нет сетки осей",
            "Опорный вид ",
            "Стена или колонна вне сетки",
        ),
        "no_masks": ("Схема «", "Контуры листа не сохранены"),
    }
    return next(
        (code for code, starts in prefixes.items() if text.startswith(starts)), "other"
    )


def _ring(points: list[Point]) -> list[Point]:
    """Эквивалент model_ifc._usable после перевода м в мм и округления STEP."""
    clean: list[Point] = []
    for x, y in points:
        if not math.isfinite(x * 1000) or not math.isfinite(y * 1000):
            raise ValueError("Неконечная координата")
        point = round(float(x * 1000), 3), round(float(y * 1000), 3)
        if not clean or point != clean[-1]:
            clean.append(point)
    if clean and clean[0] == clean[-1]:
        clean.pop()
    area2 = 0.0
    for i, (x, y) in enumerate(clean):
        u, v = clean[(i + 1) % len(clean)]
        area2 += x * v - u * y
    return clean if len(clean) >= 3 and abs(area2) >= 2 else []


def _parts(model: Model, floor: Floor) -> Iterator[tuple[Element, Part]]:
    view, frame, z = floor["view"], floor["frame"], floor["top_mm"]
    for slab in floor["slabs"]:
        key = slab["shape"]
        if key not in model["shapes_m"]:
            raise ValueError(f"Вид {view}, этаж z{z}: нет shapes_m[{key}]")
        top = slab["top_mm"]
        for n, part in enumerate(model["shapes_m"][key], 1):
            yield (
                Element(
                    frame,
                    view,
                    floor["floor"],
                    z,
                    f"{key}:{n}",
                    slab["kind"],
                    True,
                    top - slab["thickness_mm"],
                    top,
                    {"repeated_m2": slab.get("repeated_m2")},
                ),
                part,
            )
    group = floor["verticals"]
    if group and group not in model["verticals_m"]:
        raise ValueError(f"Вид {view}, этаж z{z}: нет verticals_m[{group}]")
    for item in model["verticals_m"][group] if group else []:
        for n, part in enumerate(item["polygons_m"], 1):
            yield (
                Element(
                    frame,
                    view,
                    floor["floor"],
                    z,
                    f"{view}:{item['id']}:{n}",
                    item["kind"],
                    False,
                    z,
                    z + item["height_mm"],
                    {
                        "counted_share": item.get("counted_share"),
                        "height_note": item.get("height_note"),
                    },
                ),
                part,
            )


def _prism(
    e: Element,
    index: int,
    part: Part,
    seen: set[tuple[str, int, str]],
    revision: UUID,
    project: UUID | None,
) -> Prism | None:
    # Порядок отбраковки как в model_ifc, включая резерв ключа до проверки контура.
    identity = e.frame, e.storey_mm, e.key
    if identity in seen:
        e.status = "duplicate_key"
        return None
    seen.add(identity)
    if not part:
        raise ValueError(f"Пустая часть {e.key}")
    shell = _ring(part[0])
    if not shell:
        e.status = "degenerate_shell"
        return None
    if e.top_mm - e.bottom_mm < 1:
        e.status = "invalid_depth"
        return None
    if project is not None:
        path = f"model-ifc/building/masks-{revision}-{e.frame}/storey/z{e.storey_mm}/element/{e.key}"
        e.expected_global_id = ifc_guid(uuid5(project, path))
    holes = [_ring(ring) for ring in part[1:]]
    polygon = Polygon(shell, [hole for hole in holes if hole])
    e.bounds_mm = polygon.bounds
    if not all(holes):
        # Писатель удалит это кольцо. Не доказываем контакт искусственно заполненным проёмом.
        e.status = "dropped_hole"
    if not polygon.is_valid or polygon.area <= 0:
        e.status = "invalid_polygon"
        e.notes["geometry"] = explain_validity(polygon)
    return Prism(
        index, e.frame, e.slab, e.bottom_mm, e.top_mm, polygon, e.status == "ready"
    )


def audit(
    model: Model, *, project_id: UUID | None = None, z_mm: float = 0, xy_mm: float = 0
) -> Report:
    if not all(math.isfinite(t) and t >= 0 for t in (z_mm, xy_mm)):
        raise ValueError("Допуски должны быть конечными и неотрицательными")
    if model["accepted"] is not False:
        raise ValueError("Ожидается черновик CadSheetBuildingRead")
    revision = UUID(model["revision_id"])
    views = {v["view"]: v for v in model["views"]}
    if len(views) != len(model["views"]) or len(views) != model["views_seated"]:
        raise ValueError("Ключи или число посаженных видов не согласованы")
    if any(v["frame"] not in ("volume", "building") for v in views.values()):
        raise ValueError("Неизвестная система координат")
    elements: list[Element] = []
    prisms: list[Prism] = []
    seen: set[tuple[str, int, str]] = set()
    gaps: list[dict[str, object]] = []
    by_view: dict[str, list[int]] = defaultdict(list)
    for floor in model["floors"]:
        key = floor["view"]
        if key not in views or views[key]["frame"] != floor["frame"]:
            raise ValueError(f"Этаж не согласован с видом {key}")
        for gap in floor["vertical_gaps"]:
            gaps.append({"view": key, "storey_mm": floor["top_mm"], **gap})
        for element, part in _parts(model, floor):
            index = len(elements)
            elements.append(element)
            by_view[key].append(index)
            prism = _prism(element, index, part, seen, revision, project_id)
            if prism is not None:
                prisms.append(prism)

    contacts = Contacts(prisms, z_mm, xy_mm)
    checks = [contacts.check(p) for p in prisms if not p.slab and p.usable]
    predicted = Counter(elements[p.index].view for p in prisms)
    rows: list[dict[str, object]] = []
    counts: dict[str, Counter[str]] = defaultdict(Counter)
    keys = dict.fromkeys([*views, *model["excluded"]])
    counts["totals"].update(
        views_total=model["views_total"],
        views_seated=len(views),
        described_keys=len(keys),
        keys_without_bodies=len(keys) - len(by_view),
        excluded_only_keys=len(model["excluded"].keys() - views.keys()),
        planned_parts=len(elements),
        predicted_parts=len(prisms),
        predicted_verticals=sum(not p.slab for p in prisms),
        checked_verticals=len(checks),
        without_contact=sum(c.missing in ("top", "bottom", "both") for c in checks),
        unknown_contact=sum(c.missing == "unknown" for c in checks),
        bases_without_slab_at_level=sum(
            c.bottom.slab == "no_slab_at_level" for c in checks
        ),
    )
    for key in keys:
        view = views.get(key)
        reasons = model["excluded"].get(key, [])
        codes = sorted({_reason(text) for text in reasons})
        category = (
            codes[0] if len(codes) == 1 else ("mixed" if codes else "unspecified")
        )
        if view is None:
            status = "excluded_only"
        elif not by_view[key]:
            status = "no_bodies"
        elif not predicted[key]:
            status = "writer_skipped_all"
        else:
            status = "with_bodies"
        counts["views"][status] += 1
        if status != "with_bodies":
            counts[status][category] += 1
        if not by_view[key]:
            counts["keys_without_bodies"][category] += 1
        rows.append(
            {
                "view": key,
                "descriptor": view,
                "status": status,
                "elements": by_view[key],
                "reason_codes": codes,
                "excluded": reasons,
            }
        )
    counts["parts"].update(e.status for e in elements)
    counts["missing"].update(c.missing for c in checks)
    counts["missing_exact"].update(c.missing_exact for c in checks)
    for side, faces in (
        ("bottom", [c.bottom for c in checks]),
        ("top", [c.top for c in checks]),
    ):
        counts[f"{side}_slab"].update(face.slab for face in faces)
        counts[f"{side}_vertical"].update(face.vertical for face in faces)
    return Report(
        source={
            "revision_id": str(revision),
            "job_id": model["job_id"],
            "filename": model["filename"],
            "source_sha256": model["source_sha256"],
            "masks_sha256": model["masks_sha256"],
            "generator_version": model["generator_version"],
            "grid_release_id": model["grid_release_id"],
            "accepted": False,
            "project_id": str(project_id) if project_id else None,
            "z_mm": z_mm,
            "xy_mm": xy_mm,
        },
        summary={key: dict(counter) for key, counter in counts.items()},
        views=rows,
        vertical_gaps=gaps,
        omitted={
            "beams": model["omitted_beams"],
            "capitals": model["omitted_capitals"],
            "zones": model["omitted_zones"],
        },
        elements=elements,
        checks=checks,
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "inputs", type=Path, nargs="+", help="CadSheetBuildingRead, JSON тома"
    )
    parser.add_argument(
        "--project-id", type=UUID, help="UUID проекта для ожидаемых GlobalId"
    )
    parser.add_argument("--z-mm", type=float, default=0, help="Допуск отметок граней")
    parser.add_argument(
        "--xy-mm", type=float, default=0, help="Зона поиска близких контуров"
    )
    args = parser.parse_args()
    models: list[Report] = []
    totals: dict[str, Counter[str]] = defaultdict(Counter)
    revisions: set[str] = set()
    for path in args.inputs:
        try:
            model: Model = json.loads(path.read_bytes())
            report = audit(
                model, project_id=args.project_id, z_mm=args.z_mm, xy_mm=args.xy_mm
            )
            revision = str(report.source["revision_id"])
            if revision in revisions:
                raise ValueError("Повтор ревизии в одном прогоне")
            revisions.add(revision)
        except (
            OSError,
            ValueError,
            TypeError,
            KeyError,
            AttributeError,
            GEOSException,
        ) as exc:
            parser.error(f"{path}: {exc}")
        models.append(report)
        for name, group in report.summary.items():
            totals[name].update(group)
    json.dump(
        {"schema": "kr_ifc_audit.v1", "summary": totals, "models": models},
        sys.stdout,
        default=vars,
        ensure_ascii=False,
        allow_nan=False,
        indent=2,
    )
    print()


if __name__ == "__main__":
    main()
