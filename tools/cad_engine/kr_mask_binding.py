"""Применение штатной проверки контуров к локальным результатам распознавания."""

from app.services.cad_monolith_regions import SheetRegionContext, check_plan_masks


def bind(document):
    bound = document.model_copy(deep=True)
    evidence = {}
    for page in bound.pages:
        views = page.diagnostics.region_candidates
        scope = None
        if views:
            boxes = [v.bounds_norm for v in views]
            if [v.roi for v in views] != list(range(1, len(boxes) + 1)):
                raise ValueError("Нарушена нумерация рамок")
            scope = SheetRegionContext(page.page, boxes, [], [])
        ready, notes = check_plan_masks(page, scope)
        evidence[page.page] = {"has_model": ready, "notes": notes}
    return bound, evidence


def annotate(raw):
    """Сохранить цепочки высот и исходные имена полей, не входящие в API-ответ."""
    from copy import deepcopy

    from app.contracts.cad_monolith import MonolithPagesFile

    result = deepcopy(raw)
    bound, evidence = bind(MonolithPagesFile.model_validate(result))
    for page, checked in zip(result["pages"], bound.pages, strict=True):
        for item, element in zip(page["elements"], checked.elements, strict=True):
            if "view" in element.details:
                item["details"]["view"] = element.details["view"]
    return result, evidence
