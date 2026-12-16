"""Свидетельства из ведомостей и записки. Область действия — одна ревизия."""

from __future__ import annotations

import re
from collections import Counter, defaultdict

from monolith_site import column_size, geometry
from shapely.geometry import Polygon
from site_elevation import Storey, lines, marks
from site_register import Register
from site_sections import stamped

type Size = tuple[str, int, int]


def schedule(book: Register, request: dict, scene: dict, passport: dict) -> None:
    """Ведомость относится ко всему листу, а не к каждому типовому виду."""
    grouped: dict[int, Counter[str]] = defaultdict(Counter)
    for row in scene["levels"]:
        ref = row["vertical_view"]
        if ref:
            grouped[request["views"][ref]["page"]][ref] += 1
    for n, refs in grouped.items():
        records = request["columns"].get(str(n), [])
        if not records:
            continue
        expected: Counter[Size] = Counter()
        observed: Counter[Size] = Counter()
        for item in records:
            a, b = sorted(item["size"])
            expected[item["kind"], a, b] += item["count"]
            book.sources.setdefault(n, []).append(
                {"page": n, "region": item["region"], "quote": item["quote"]}
            )
        occurrences = []
        for ref, repeats in refs.items():
            for i, part in enumerate(scene["views"][ref]["verticals_m"]):
                shape = geometry([part])
                if not isinstance(shape, Polygon) or shape.interiors:
                    continue
                hits = [s for s in expected if column_size(shape, [[s[1], s[2]]], 12)]
                if len(hits) == 1:
                    observed[hits[0]] += repeats
                    occurrences.append(
                        {"view": ref, "index": i, "size": hits[0], "repeats": repeats}
                    )
        key = f"schedule:{n}"
        tops = [r["top_mm"] for r in scene["levels"] if r["vertical_view"] in refs]
        book.view(key, n, "pairs", tops)
        book.views[key]["data"]["instances"] = occurrences
        book.views[key]["data"]["repeats"] = dict(refs)
        for ref in refs:
            book.layers[key].extend(
                layer
                for layer in book.layers[f"pairs:{ref}"]
                if layer["kind"] == "vertical"
            )
        entry = passport["plans"][str(n)]["schedule"]
        listed = set(entry["floors"]) if entry else set()
        floors = {
            int(r["label"].split()[-1])
            for r in scene["levels"]
            if r["vertical_view"] in refs
        }
        book.checks["column_schedules"] += 1
        book.checks["column_sizes"] += len(expected)
        book.checks["unique_sections"] += len(occurrences)
        book.checks["repeated_sections"] += sum(observed.values())
        book.checks["listed_sections"] += sum(expected.values())
        if listed != floors:
            book.add(
                key,
                "schedule_scope",
                f"Этажи ведомости {sorted(listed)}, в пробе {sorted(floors)}",
            )
        for size, count in sorted(expected.items()):
            if observed[size] == count:
                book.checks["matching_sizes"] += 1
                continue
            kind, a, b = size
            title = "Колонны" if kind == "column" else "Пилоны"
            book.add(
                key,
                "schedule_count",
                f"{title} {a}×{b}: по ведомости {count}, однозначных следов с повторами {observed[size]}. Проверить охват секций и слитные контуры.",
                target=f"{kind}/{a}x{b}",
                measurement={
                    "expected": count,
                    "observed": observed[size],
                    "unit": "pcs",
                },
            )


def fragment_marks(book: Register, passport: dict) -> None:
    levels = {
        z
        for key, view in book.views.items()
        if key.startswith("fragment:")
        for z in view["levels_mm"]
    }
    if not levels:
        return
    for item in passport["sections"]:
        n = item["target"]
        if not n:
            continue
        page = book.sheet(n)
        if not any(t == item["quote"] for t, _ in lines(page)):
            continue
        points = [m for m in marks(page) if m.z in levels]
        key = f"section/fragment:{n}"
        book.view(key, n, "fragment", sorted(levels))
        book.sources[n] = [item]
        book.views[key]["data"]["marks"] = [(m.x, m.y, m.z) for m in points]
        missing = levels.difference(m.z for m in points)
        note = "Шифр штампа не подтверждён. " if not stamped(page, item) else ""
        book.add(
            key,
            "section_scope",
            f"{note}В тексте разреза найдены отметки {sorted(levels - missing)} мм. Нет привязки линии сечения к диапазону осей.",
        )


def special_levels(book: Register, key: str, rows: list[Storey]) -> None:
    """Совпавшая отметка не подтверждает номер или назначение этажа."""
    page = book.sheet(book.views[key]["page"])
    labels = [
        (t, r)
        for t, r in lines(page)
        if re.fullmatch(r"технический (чердак|этаж)|антресоль", t, re.IGNORECASE)
    ]
    for mark in marks(page):
        for title, (x, y, a, b) in labels:
            if not (0 < mark.x - a < 5 * mark.h and abs(y - mark.y) < mark.h):
                continue
            for row in rows:
                if row["top_mm"] == mark.z and re.search(
                    r"этаж\s+\d+$", row["label"], re.IGNORECASE
                ):
                    book.add(
                        key,
                        "level_role",
                        f"{row['label']}: на разрезе «{title}», {mark.z} мм",
                        (x, y, mark.x + 5 * mark.h, b),
                        levels=[mark.z],
                        target=row["slab_view"],
                    )


def documents(
    book: Register,
    passport: dict,
    review: dict,
    with_elements: set[int],
    recovered: set[int] | None = None,
) -> None:
    book.context = {
        name: passport[name]
        for name in ("declarations", "column_lists", "unlinked", "sections")
    }
    covered = {v["page"] for v in book.views.values() if v["levels_mm"]}
    held = {r["page"]: r["reason"] for r in review.get("held", []) if "page" in r}
    plan_pages: set[int] = set()
    for name, plan in passport["plans"].items():
        n = int(name)
        citations = list(plan["stamps"])
        if plan["schedule"]:
            citations.append(plan["schedule"])
        citations.extend(passport["checks"].get(name, []))
        if citations:
            book.sources.setdefault(n, []).extend(citations)
        reason = held.get(n, plan["excluded"])
        if plan["kind"] or plan["axes"]:
            plan_pages.add(n)
        missing = (
            n not in covered
            and reason
            and n in plan_pages
            and not (recovered and n in recovered)
        )
        if not (missing or plan["issues"]):
            continue
        key = f"document:{n}"
        book.view(key, n, ", ".join(plan["grids"]), plan["marks_mm"])
        titles = [s["title"] for s in plan["axes"] if s["title"]]
        if plan["issues"]:
            # В паспорте есть только виды с сеткой: показать также исходные заголовки
            # без сетки. Они не подтверждают привязку к уровню.
            page = book.sheet(n)
            for text, (x, y, _, _) in lines(page):
                if (
                    y < page.rect.height * 0.9
                    and re.match(
                        r"^(?:Схема расположени[ея]|Фрагмент плит)", text, re.IGNORECASE
                    )
                    and not any(t.startswith(text) for t in titles)
                ):
                    titles.append(f"PDF ({x:.0f}, {y:.0f} pt), без привязки: {text}")
        book.views[key]["data"]["titles"] = titles
        for index, issue in enumerate(plan["issues"]):
            book.add(key, "passport", issue, target=str(index))
        if missing:
            heading = (
                plan["title"] or (plan["schedule"] or {}).get("quote") or f"PDF {n}"
            )
            book.add(key, "missing_plan", f"{heading} · {reason}")
    for grid, info in passport["grids"].items():
        for item in passport["declarations"]:
            if item["scope"] != f"корпус {grid}" or not info["gaps"]:
                continue
            n = item["page"]
            key = f"declaration/{grid}:{n}"
            book.view(key, n, grid, [])
            book.sources.setdefault(n, []).append(item)
            book.add(
                key,
                "missing_floor",
                f"В записке: {item['quote']}. В срезе нет поэтажных планов: {info['gaps']}",
            )
            break
    if not book.checks["plan_views"]:
        # Адрес сигнала — первый план без элементов, не случайная запись
        # паспорта (часто это обложка или общие данные).
        empty = plan_pages - with_elements - (recovered or set())
        n = min(empty or plan_pages or {int(k) for k in passport["plans"]} or {1})
        key = f"volume:{n}"
        book.view(key, n, "", [])
        if not plan_pages:
            detail = "Назначение тома не установлено: в срезе нет опознанных планов или сеток"
        elif recovered:
            detail = (
                f"Листов с отдельными контурами на проверку: {len(recovered)}. "
                "Без общей привязки и уровней 3D."
            )
        elif empty == plan_pages:
            detail = (
                f"На всех листах с признаками плана ({len(empty)}) отсутствуют элементы"
            )
        else:
            detail = (
                "Есть элементы, но не построена проекция. Проверьте привязки и уровни"
            )
        book.add(
            key,
            "no_model",
            detail,
            measurement={"plan_pages": len(plan_pages), "without_elements": len(empty)},
        )
