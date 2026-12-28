"""Независимая сверка подписи сечения балки с данными маски.

Порядок в подписи — ширина х высота, мм. ok только у одного постоянного сечения,
точно совпавшего с данными. Переменное сечение не сводится к одному числу.
"""

import re
from typing import TypedDict, TypeGuard


class Result(TypedDict):
    code: str
    ok: bool
    evidence: dict[str, object]


# Сравнение ниже отсекает также nan, inf и целые, не представимые во float.
_LIMIT = 1e12

# После casefold: одинаковые на вид знаки кириллицы и латиницы, умножение, тире.
_SAME = str.maketrans(
    {
        "х": "x",
        "×": "x",
        "✕": "x",
        "*": "x",
        "н": "h",
        "м": "m",
        "с": "c",
        "…": "...",
        "÷": "...",
        "‑": "-",
        "–": "-",
        "—": "-",
        "−": "-",
    }
)
_NUM = r"(?<![0-9])[1-9][0-9]{1,3}(?![0-9])"
_SPAN = rf"{_NUM}(?: ?(?:\.{{2,3}}|-) ?{_NUM}|(?: ?/ ?{_NUM})+)?"
_PAIR = re.compile(rf"{_NUM} ?x ?{_NUM}")
_SECTION = re.compile(rf"(?P<b>{_SPAN}) ?x ?(?P<h>{_SPAN})(?P<mark> ?\( ?h ?\))?")
# Марка отделена пробелом. «Балка 1 200х600» не разбираем: 200 или 1200, неизвестно.
_MARK = re.compile(r"^(?:балка )?(?:бm?-?[0-9]{1,3}(?:[.-][0-9]{1,3})?:? )?")
_MM = re.compile(r"(?<=[0-9)]) ?mm(?:(?!\w)|(?=x))")
_OTHER_UNIT = re.compile(
    r"[0-9)] ?(?!(?:x|h)(?!\w))(?:[a-zа-я]{1,3}(?!\w)|[\"″'′])"
    r"|[0-9][.,][0-9]+ ?x|x ?[0-9]+[.,][0-9]"
)


def _number(value: object) -> TypeGuard[int | float]:
    return (type(value) is int or type(value) is float) and 0 < value < _LIMIT


def _span(text: str, actual: float) -> dict[str, object]:
    values = [int(v) for v in re.findall(r"[0-9]+", text)]
    lo, hi = min(values), max(values)
    if len(values) == 1:
        kind = "constant"
    else:
        kind = "steps" if "/" in text else "range"
    return {
        "kind": kind,
        "values": values,
        "min": lo,
        "max": hi,
        # Между ступенями размеров нет, поэтому попадание — только в саму ступень.
        "inside": lo <= actual <= hi if kind == "range" else actual in values,
    }


def classify(label: object, width_mm: object, height_mm: object) -> Result:
    """Коды: exact, variable, conflict, multiple_labels, unknown_units,
    implicit_section, invalid_data. ok=True только вместе с exact."""
    if (
        not isinstance(label, str)
        or not label.strip()
        or not _number(width_mm)
        or not _number(height_mm)
    ):
        bad = [
            name
            for name, good in (
                ("label", isinstance(label, str) and bool(label.strip())),
                ("width_mm", _number(width_mm)),
                ("height_mm", _number(height_mm)),
            )
            if not good
        ]
        return {"code": "invalid_data", "ok": False, "evidence": {"fields": bad}}

    evidence: dict[str, object] = {
        "label": label,
        "width_mm": width_mm,
        "height_mm": height_mm,
    }

    def refuse(code: str) -> Result:
        return {"code": code, "ok": False, "evidence": evidence}

    text = _MARK.sub("", " ".join(label.casefold().translate(_SAME).split()))
    text, units = _MM.subn(" ", text)
    text = " ".join(text.split())

    pairs = _PAIR.findall(text)
    if len(pairs) > 1:
        evidence["sections"] = pairs
        return refuse("multiple_labels")
    if _OTHER_UNIT.search(text):
        return refuse("unknown_units")
    match = _SECTION.fullmatch(text)
    if match is None:
        return refuse("implicit_section")

    width = _span(match["b"], width_mm)
    height = _span(match["h"], height_mm)
    evidence.update(
        width=width,
        height=height,
        height_marked=match["mark"] is not None,
        units="mm" if units else "assumed_mm",
    )
    # Двузначный размер без единиц похож на сантиметры.
    if not units and any(int(v) < 100 for v in re.findall(r"[0-9]+", text)):
        return refuse("unknown_units")
    if width["kind"] != "constant" or height["kind"] != "constant":
        evidence["inside"] = bool(width["inside"] and height["inside"])
        return refuse("variable")
    mismatch = [
        name
        for name, span in (("width", width), ("height", height))
        if not span["inside"]
    ]
    if mismatch:
        evidence["mismatch"] = mismatch
        return refuse("conflict")
    return {"code": "exact", "ok": True, "evidence": evidence}
