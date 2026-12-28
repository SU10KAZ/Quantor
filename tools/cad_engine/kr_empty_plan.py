"""Узкий допуск к пробной сборке вместо единственного плана без высот.

Сравнение исходников и проверка сохранности тел всей сборки остаются у вызывающего.
"""

import re
from collections import Counter

import kr_retry_guard as guard

_UPRIGHTS = ("vertical", "wall", "column", "pillar", "core_candidate")
_HORIZONTAL = re.compile(r"горизонтальн|\bпл[иа]т|\b(?:по|пере)крыти", re.IGNORECASE)
_LEVEL_SOURCES = ("title", "label", "label_column", "section", "table")
_AMBIGUOUS = "ambiguous_levels"
_EDIT_PREFIXES = ("protected", "edited", "manual", "user_edit", "override")
_FLAGS = ("locked", "accepted", "is_manual", "is_edited", "is_protected")
_MANUAL_SOURCES = ("manual", "edited", "user", "human")
_OLD_VALUES = ("height_mm", "candidate_mm", "top_mm", "plate_mm", "holes", "mm")
_RISK_REASONS = ("slab_unconfirmed", "slab_edge_gap", "slab_hole", "view_skipped")


def _automatic(value: object, side: str, path: tuple = ()) -> None:
    """Правка или защита могла относиться и к отдельной маске, и к её основанию."""
    if isinstance(value, list):
        for item in value:
            _automatic(item, side, path + ("[]",))
    elif isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise guard.Refusal("bad_page", side=side)
            # Статистика сегментации — счётчик, а не утверждение масок человеком.
            if (
                path
                in (("diagnostics", "faces_level2"), ("diagnostics", "faces_level1"))
                and key == "accepted"
                and type(item) is int
                and 0 <= item <= value.get("total", -1)
            ):
                continue
            if item is None or item is False or key == "polygons_pt":
                continue
            if (
                key.startswith(_EDIT_PREFIXES)
                or key in _FLAGS
                or (
                    (key.endswith("source") or key in ("origin", "mode", "basis"))
                    and isinstance(item, str)
                    and item.casefold().partition("_")[0] in _MANUAL_SOURCES
                )
            ):
                raise guard.Refusal("protected_masks", side=side, field=key)
            _automatic(item, side, path + (key,))


def _plans(page: dict, side: str) -> dict:
    diag = page["diagnostics"]
    plans = diag.get("plan_views")
    if (
        not isinstance(plans, dict)
        or not isinstance(plans.get("views"), list)
        or plans.get("failed") is not None
        or plans.get("unscaled")
        or diag.get("view_skipped")
    ):
        raise guard.Refusal("bad_plan_views", side=side)
    return plans


def _outline(parts: object) -> bool:
    """Допустимо самопересечение, но не потеря кольца или повреждение записи."""
    if not isinstance(parts, list) or not parts:
        return False
    for part in parts:
        if not isinstance(part, list) or len(part) != 1:
            return False
        ring = part[0]
        if not isinstance(ring, list) or len(ring) < 4 or ring[0] != ring[-1]:
            return False
        if not all(
            isinstance(point, list)
            and len(point) == 2
            and all(type(x) in (int, float) and -1e7 < x < 1e7 for x in point)
            for point in ring
        ):
            return False
    return True


def _empty(page: dict, broken: str) -> dict[str, int]:
    plans = _plans(page, "before")
    diag = page["diagnostics"]
    missing = plans.get("without_masks")
    if (
        page["status"] != "ok"
        or len(plans["views"]) != 1
        or not isinstance(missing, list)
        or not all(isinstance(t, str) for t in missing)
        or not any(_HORIZONTAL.search(t) for t in missing)
        or any(
            diag.get(k)
            for k in ("plates", "plan_evidence", "slab_frames", "opening_reviews")
        )
    ):
        raise guard.Refusal("not_empty_plan", side="before")
    view = plans["views"][0]
    if (
        not isinstance(view, dict)
        or view["roi"] is not None
        or view["main"] is not None
        or view.get("plates") != {}
        or view.get("tops_mm") != []
        or view.get("source") is not None
        or view.get("reason") != _AMBIGUOUS
        or view.get("repeats", {}) != {}
        or not isinstance(view.get("uprights"), dict)
    ):
        raise guard.Refusal("not_empty_plan", side="before")

    # Обычная проверка оборвалась на первой ошибке. Проверяем и весь хвост списка.
    masks: dict[str, str] = {}
    for element in page["elements"]:
        name, kind = element["id"], element["class"]
        details = element.get("details", {})
        if (
            not isinstance(name, str)
            or not name.strip()
            or name in masks
            or kind not in (*_UPRIGHTS, "review", "core", "other")
            or not isinstance(details, dict)
            or (
                kind in (*_UPRIGHTS, "core", "other")
                and not _outline(element.get("polygons_pt"))
            )
            or details.get("reason") in _RISK_REASONS
            or any(
                row.get(key) is not None
                for row in (element, details)
                for key in _OLD_VALUES
            )
        ):
            raise guard.Refusal("before_mask_at_risk", side="before")
        masks[name] = kind
    counts = Counter(masks.values())
    for kind, total in page.get("totals", {}).items():
        if type(total["n"]) is not int or total["n"] != counts[kind]:
            raise guard.Refusal("before_mask_at_risk", side="before")
    uprights = view["uprights"]
    if (
        masks.get(broken) not in _UPRIGHTS
        or uprights.keys() != {k for k, v in masks.items() if v in _UPRIGHTS}
        or any(parts != [{"reason": _AMBIGUOUS}] for parts in uprights.values())
    ):
        raise guard.Refusal("before_height_at_risk", side="before")
    return dict(counts)


def _proven(page: dict, facts: dict) -> list[str]:
    """Сверяем маски, которые прошли guard, с расчётными записями тех же рамок."""
    views = _plans(page, "after")["views"]
    frames = page["diagnostics"]["region_candidates"]
    rois = {str(frame["roi"]) for frame in frames}
    if (
        len(rois) < 2
        or len({tuple(frame["bounds_norm"]) for frame in frames}) != len(rois)
        or set(facts["new_views"]) != rois
        or len(views) != len(rois)
    ):
        raise guard.Refusal("multiple_views_required", side="after")

    slabs = {
        e["id"]: e["details"]["roi"]
        for e in page["elements"]
        if e["class"] == "slab" and not e["details"].get("outside_grid")
    }
    if not slabs or facts["held_plates"] or set(facts["new_plates"]) != slabs.keys():
        raise guard.Refusal("unproven_slabs", side="after")
    proven: list[str] = []
    for view in views:
        roi = view["roi"]
        if type(roi) is not int or roi < 1 or str(roi) not in rois:
            raise guard.Refusal("bad_plan_views", side="after")
        rois.remove(str(roi))
        plates = view["plates"]
        owned = {k for k, r in slabs.items() if type(r) is int and r == roi}
        if not isinstance(plates, dict) or plates.keys() != owned:
            raise guard.Refusal("plate_binding", side="after", roi=roi)
        if not owned:  # Вторая рамка может быть схемой одних вертикалей.
            continue
        tops = view.get("tops_mm")
        if (
            view.get("main") not in owned
            or view.get("reason") is not None
            or view.get("tops_disputed")
            or view.get("source") not in _LEVEL_SOURCES
            or not isinstance(tops, list)
            or not tops
            or not all(type(z) is int for z in tops)
            or sorted(set(tops)) != tops
        ):
            raise guard.Refusal("unproven_levels", side="after", roi=roi)
        for name, plate in plates.items():
            top = plate.get("top_mm")
            if (
                plate.get("confirmed", True) is not True
                or plate.get("source") not in ("region", "label")
                or type(plate.get("mm")) is not int
                or plate["mm"] <= 0
                or plate.get("reason") is not None
                or plate.get("candidate_mm") is not None
                or plate.get("unresolved")
                or view.get("repeats", {}).get(name)
                or (top is not None and (type(top) is not int or top not in tops))
            ):
                raise guard.Refusal("unproven_slab", side="after", element=name)
            proven.append(name)
    if set(proven) != slabs.keys():
        raise guard.Refusal("plate_binding", side="after")
    return proven


def _repeat_slabs(after, other, first, facts):
    """Допуск только измеренных фрагментов в пробу. Спорные края не достраиваем."""
    _automatic(other, "after")
    test = guard.assess({**first, "status": "no_plan", "elements": []}, other)
    if not test["ok"]:
        raise guard.Refusal("repeat_invalid")
    if len(facts["new_views"]) < 2 or not facts["new_plates"]:
        raise guard.Refusal("multiple_views_required")
    views = _plans(after, "after")["views"]
    extra = _plans(other, "after")["views"]
    if len(views) != len(facts["new_views"]) or len(extra) != len(views):
        raise guard.Refusal("bad_plan_views")

    def items(p):
        return {
            e["id"]: e
            for e in p["elements"]
            if e["class"] in ("slab", "slab_hole", "zone", "unresolved_zone")
        }

    def bounds(p):
        return {
            v["roi"]: v["bounds_norm"] for v in p["diagnostics"]["region_candidates"]
        }

    masks = items(after)
    if masks != items(other):
        raise guard.Refusal("repeat_geometry")
    proven = []
    pending = []
    for view, second in zip(views, extra, strict=True):
        roi = view["roi"]
        if roi != second["roi"] or str(roi) not in facts["new_views"]:
            raise guard.Refusal("bad_plan_views")
        owned = {
            k
            for k, e in masks.items()
            if e["class"] == "slab" and e["details"]["roi"] == roi
        }
        if not owned:
            continue
        scales = [
            d["diagnostics"]["view_scales"][str(roi)]["mm_per_pt"]
            for d in (after, other)
        ]
        if scales[0] != scales[1] or bounds(after)[roi] == bounds(other)[roi]:
            raise guard.Refusal("repeat_window")
        if any(
            view.get(k) != second.get(k)
            for k in ("plates", "main", "title", "tops_mm", "source")
        ):
            raise guard.Refusal("repeat_levels")
        if (
            view.get("reason")
            or view.get("tops_disputed")
            or view.get("source") not in _LEVEL_SOURCES
            or not view["tops_mm"]
            or view["main"] not in owned
        ):
            raise guard.Refusal("unproven_levels")
        for name in sorted(owned):
            entry = view["plates"][name]
            if (
                entry.get("mm") is None
                and entry.get("top_mm") is None
                and entry.get("reason") == "no_label"
            ):
                pending.append(name)
                continue
            z = entry["top_mm"]
            if (
                type(z) is not int
                or type(entry["mm"]) is not int
                or entry["mm"] <= 0
                or entry.get("source") != "region"
                or entry.get("reason")
                or entry.get("unresolved")
                or entry.get("candidate_mm") is not None
                or entry.get("confirmed", True) is not True
                or entry["mm"] not in entry["labels_mm"]
                or not guard._numbers(entry["label_pt"], 4)
                or view.get("repeats", {}).get(name)
                or masks[name]["details"].get("outside_grid")
                or (name == view["main"] and z not in view["tops_mm"])
            ):
                raise guard.Refusal("unproven_slab", element=name)
            proven.append(name)
        if view["main"] not in proven:
            raise guard.Refusal("unproven_main")
    if not proven:
        raise guard.Refusal("no_proven_plate")
    facts.update(
        without_label=pending,
        edge_review=sorted(set(proven) & set(facts["held_plates"])),
        repeat_checked=True,
    )
    return proven


def assess_empty(before: dict, after: dict, *, repeat=None) -> dict:
    """Только для bad_geometry исходной страницы. Допуск не означает приёмку."""
    try:
        first = guard.assess(before, after)
        if first["ok"]:
            raise guard.Refusal("not_empty_plan")
        if first["code"] != "bad_geometry" or first["evidence"].get("side") != "before":
            return first
        broken = first["evidence"]["element"]
        _automatic(before, "before")
        counts = _empty(before, broken)

        # Сохраняем личность и геометрию листа, проверяем новый разбор с нуля.
        trial = guard.assess({**before, "status": "no_plan", "elements": []}, after)
        if not trial["ok"]:
            return trial
        _automatic(after, "after")
        facts = trial["evidence"]
        proven = (
            _proven(after, facts)
            if repeat is None
            else _repeat_slabs(after, repeat, before, facts)
        )
        facts.update(
            before=counts,
            unproven_before=len(before["elements"]),
            invalid_before=broken,
            proven_slabs=proven,
        )
        return {"ok": True, "code": "empty_plan_recovered", "evidence": facts}
    except guard.Refusal as error:
        code, evidence = error.code, error.evidence
    except (AttributeError, KeyError, TypeError, ValueError, RecursionError):
        code, evidence = "bad_page", {}
    return {"ok": False, "code": code, "evidence": {**evidence, "accepted": False}}
