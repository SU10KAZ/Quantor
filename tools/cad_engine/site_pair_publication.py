"""Подготовка пробных высот и соседних заливок из проверенного среза пар КР."""

import re
from itertools import pairwise
from typing import TypedDict

from site_contacts_check import Part
from site_pair_masks import Source


class Caption(TypedDict):
    page: int
    target: int
    quote: str


def _marks(title: str) -> set[int]:
    return {
        int(s.translate(str.maketrans("−", "-", ".,")))
        for s in re.findall(r"[+−-]\d{1,3}[.,]\d{3}(?!\d)", title)
    }


def _rings(parts: list[Part], basis: Source) -> list[Part]:
    """Возвращаем исходные кольца в неповёрнутые pt PDF, без упрощения."""
    dx, dy = basis["offset_mm"]
    k = basis["mm_per_pt"]
    w, h = basis["size_pt"]
    if basis["rotation"] not in (0, 90) or not 0 < k <= 500:
        raise ValueError("invalid_projection")

    def point(x: float, y: float) -> tuple[float, float]:
        a, b = (1000 * x - dx) / k, (dy - 1000 * y) / k
        if not (0 <= a <= w and 0 <= b <= h):
            raise ValueError("outside_pdf")
        return (b, w - a) if basis["rotation"] else (a, b)

    return [[[point(*p) for p in ring] for ring in part] for part in parts]


def side_masks(view: str, basis: Source, evidence: dict) -> list[dict]:
    """Отдельный ID для замечаний. Не добавляем в slabs_m исходного вида."""
    masks = []
    for i, part in enumerate(evidence.get("other_contours", [])):
        if not part.get("separate_slab") or not part["complete"] or part["inside_hull"]:
            continue
        masks.append(
            {
                "id": f"{view}:side:{i + 1}",
                "class": "side_slab",
                "polygons_pt": _rings(part["parts_m"], basis),
                "details": {
                    "view": view,
                    "source": "site.side.v1",
                    "accepted": False,
                    "labels_mm": part["labels"],
                },
            }
        )
    return masks


def side_levels(
    basis: Source, title: str, schedule: Caption | None, labels: list[tuple[int, int]]
) -> dict[int, int | None]:
    """Повторение вида — по полному совпадению заголовка и распознанной ведомости."""
    marks = set(basis["marks"])
    if (
        not schedule
        or schedule["target"] != basis["page"]
        or _marks(title) != marks
        or _marks(schedule["quote"]) != marks
        or re.search(r"секци", title + schedule["quote"], re.IGNORECASE)
        or any(z not in marks for z, _ in labels)
    ):
        return {}
    result: dict[int, int | None] = {}
    for z in sorted(marks):
        sizes = {t for mark, t in labels if mark == z}
        result[z] = next(iter(sizes)) if len(sizes) == 1 else None
    return result


def height_sources(
    levels: list[dict], plans: dict[str, dict], review: dict
) -> dict[str, dict]:
    """Проверяем обе отметки на одном разрезе. Не выбираем размер большинством."""
    sources = {}
    for lo, hi in pairwise(levels):
        if lo["vertical_top_mm"] is not None or lo["grid"] != hi["grid"]:
            continue
        floor = re.fullmatch(r"Этаж (\d+)", lo["label"])
        if not floor or hi["label"] != f"Этаж {int(floor[1]) + 1}":
            continue
        n = int(floor[1])
        a, b = lo["top_mm"], hi["top_mm"]
        pages = set()
        notes = []
        scheduled = set()
        sections = set()
        heights: set[int] = set()
        for row in (lo, hi):
            page = row["slab_view"].split(".")[0]
            caption = plans[page].get("schedule")
            if (
                caption
                and caption["target"] == int(page)
                and row["top_mm"] in _marks(caption["quote"])
            ):
                pages.add(caption["page"])
                scheduled.add(row["top_mm"])
                notes.append(f"Ведомость PDF {caption['page']}: {caption['quote']}")
        for page, marks in review["section_levels"].items():
            if marks.get(str(n)) != [a] or marks.get(str(n + 1)) != [b]:
                continue
            pages.add(int(page))
            sections.add(int(page))
            pairs = {
                (c["short_mm"], c["long_mm"])
                for c in review["section_chains"].get(page, [])
                if c["floor"] == n
                and c["mark_mm"] == a
                and c["short_mm"] + c["long_mm"] == b - a
            }
            text = f"Этаж {n} · разрез PDF {page}: {a} → {b} мм."
            if pairs:
                heights.update(h for _, h in pairs)
                text += " Плита / высота: " + "; ".join(
                    f"{t} / {h} мм" for t, h in sorted(pairs)
                )
                if len(pairs) > 1:
                    text += " — неоднозначно"
            notes.append(text)
        conflict = len(heights) > 1
        for held in review["held"]:
            if held.get("after_floor") != n:
                continue
            if held.get("reason") == "section_depth_conflict":
                conflict = True
                pages.update(c["page"] for c in held["chains"])
                notes.append(
                    f"В плане {held['plan_mm']} мм. Размеры разреза требуют локальной привязки."
                )
            for page in held.get("pages", []):
                caption = plans[str(page)].get("schedule")
                if caption and caption["target"] == page:
                    pages.update((page, caption["page"]))
                    notes.append(f"Ведомость PDF {caption['page']}: {caption['quote']}")
        sources[f"{lo['slab_view']}:{a}"] = {
            "next_top_mm": b,
            "matched": scheduled == {a, b} and bool(sections) and not conflict,
            "clear_mm": sorted(heights),
            "pages": sorted(pages),
            "notes": list(dict.fromkeys(notes)),
        }
    return sources


def publication(data: dict, inputs: dict) -> dict:
    """Дополнение среза после повторной сверки. Один и тот же лист публикуется раз."""
    scene = data["pair_scenes"]["pairs"]
    plans = data["passport"]["plans"]
    review = data["pair_review"]
    masks = []
    views = {}
    levels = []
    for key in sorted({r["slab_view"] for r in scene["levels"]}):
        basis = data["pairs"]["views"][key]
        evidence = review["evidence"][key]
        extra = side_masks(key, basis, evidence)
        masks.extend(extra)
        # Несколько отдельных заливок требуют собственной проверки принадлежности.
        if len(extra) != 1:
            continue
        part = next(p for p in evidence["other_contours"] if p.get("separate_slab"))
        page = basis["page"]
        plan = plans[str(page)]
        schedule = plan.get("schedule")
        for z, thickness in side_levels(
            basis, plan["title"], schedule, part["labels"]
        ).items():
            views[key] = {
                "slabs_m": part["parts_m"],
                "verticals_m": [],
                "residual_mm": basis["residual_mm"],
            }
            levels.append(
                {
                    "slab_view": key,
                    "vertical_view": None,
                    "top_mm": z,
                    "vertical_top_mm": None,
                    "thickness_mm": thickness,
                    "label": f"Соседняя часть · PDF {page}",
                    "note": (
                        f"По заголовку и ведомости PDF {schedule['page']}. "
                        + (
                            f"Местная марка: {thickness} мм."
                            if thickness
                            else "Без местной толщины — только поверхность."
                        )
                    ),
                    "zone": "tower",
                    "grid": None,
                }
            )
    return {
        "accepted": False,
        "inputs": inputs,
        "height_sources": height_sources(scene["levels"], plans, review),
        "masks": masks,
        "side": {
            "accepted": False,
            "views": views,
            "levels": sorted(levels, key=lambda row: row["top_mm"]),
        },
    }
