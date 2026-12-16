"""Растровый эталон по типам кладки и монолита из легенды (`ref_raster.json`).

Файл делает офлайн-скрипт вне git (по маске-PDF с заливками по типам). Формат
`quantor.benchmark_outline.ref_raster.v1`:

- `source` — откуда маска: `file`, `sha256` (обязательны), `page`, `method` и прочее
  описательное;
- `frame` — перевод pt -> мм: `mm_per_pt` и `origin_pdf_display_pt` [x, y]. Координаты
  walls.json: x_мм = (x_pt - x0) * k, y_мм = (y0 - y_pt) * k (ось y вверх);
- `step_mm` — шаг сетки; ячейка (i, j) покрыта, если её центр ((i + 0.5) * шаг,
  (j + 0.5) * шаг) в маске — как в raster.py;
- `params` — параметры, с которыми построена маска (палитра, допуски), только для справки;
- `types` — список типов: `key`, `label`, `class` (masonry | monolith), `nominal_mm`
  (номинальная толщина: по ней площадь переводится в «метры»), `material_codes`
  (необязательно: коды material_hint движка, однозначно указывающие на тип), `rows` —
  {"<j>": [[a, b], ...]} с полуинтервалами [a, b) индексов ячеек;
- `doors` — необязательный список дверей эталона (проёмов): `id`, `width_mm` (радиус сектора
  створки; у двустворчатой — сумма), `centers_mm` (центр проёма — середина полотна; один
  вариант, а если направление полотна по маске не определено, два), `block_center_mm` (центр
  описанного квадрата сектора — для дверей движка без разрыва стены), `blade_source`
  (wall_mask | pair | ambiguous), `leaves` — створки: `hinge_mm` (вершина сектора, петля),
  `radius_mm`, `blade_end_mm` (конец полотна вдоль проёма), `swing` (единичный вектор
  открывания в помещение); при неопределённом полотне `blade_end_mm` и `swing` — null,
  `candidate_ends_mm` — два варианта. Координаты в мм системы walls.json.
"""

from dataclasses import dataclass, field
from pathlib import Path

from .door_assignment import vector
from .jsonx import Json, JsonObject, arr, load_json, num, obj, text
from .raster import Point, Rows

SCHEMA = "quantor.benchmark_outline.ref_raster.v1"
CLASSES = ("masonry", "monolith")
BLADE_SOURCES = ("wall_mask", "pair", "ambiguous")


@dataclass(frozen=True)
class RefDoor:
    id: str
    width_mm: float
    centers_mm: tuple[Point, ...]
    block_center_mm: Point
    blade_source: str
    leaves: int
    host_id: str | None = None
    direction: Point | None = None


@dataclass(frozen=True)
class RefType:
    key: str
    label: str
    cls: str
    nominal_mm: float
    material_codes: tuple[str, ...]
    rows: Rows = field(repr=False)


@dataclass(frozen=True)
class RefRaster:
    source_file: str
    source_sha256: str
    mm_per_pt: float
    origin_pt: tuple[float, float]
    step_mm: float
    types: tuple[RefType, ...]
    doors: tuple[RefDoor, ...] = ()


def _bad(message: str) -> ValueError:
    return ValueError(f"ref_raster.json: {message}")


def _parse_rows(raw: Json, key: str) -> Rows:
    if not isinstance(raw, dict):
        raise _bad(f"тип {key}: rows должен быть объектом")
    rows: Rows = {}
    for row_key, value in raw.items():
        try:
            j = int(row_key)
        except ValueError:
            raise _bad(f"тип {key}: ключ строки {row_key!r} не целое число") from None
        previous = None
        intervals: list[tuple[int, int]] = []
        for item in arr(value):
            pair = arr(item)
            a = num(pair[0]) if len(pair) == 2 else None
            b = num(pair[1]) if len(pair) == 2 else None
            if a is None or b is None or a != int(a) or b != int(b) or not a < b:
                raise _bad(f"тип {key}, строка {j}: интервал {item!r} — ждали [a, b), a < b")
            lo, hi = int(a), int(b)
            if previous is not None and lo <= previous:
                raise _bad(f"тип {key}, строка {j}: интервалы не по возрастанию или слипаются")
            previous = hi
            intervals.append((lo, hi))
        if intervals:
            rows[j] = intervals
    return dict(sorted(rows.items()))


def _parse_type(raw: Json) -> RefType:
    item = obj(raw)
    key, label, cls = (text(item.get(k)) for k in ("key", "label", "class"))
    if not key or not label:
        raise _bad("у типа обязательны key и label")
    if cls not in CLASSES:
        raise _bad(f"тип {key}: class должен быть одним из {CLASSES}")
    nominal = num(item.get("nominal_mm"))
    if nominal is None or nominal <= 0:
        raise _bad(f"тип {key}: nominal_mm должен быть положительным числом")
    codes = [text(c) for c in arr(item.get("material_codes"))]
    if any(c is None for c in codes):
        raise _bad(f"тип {key}: material_codes — список строк")
    return RefType(
        key=key,
        label=label,
        cls=cls,
        nominal_mm=nominal,
        material_codes=tuple(c for c in codes if c is not None),
        rows=_parse_rows(item.get("rows"), key),
    )


def _point(raw: Json, what: str) -> Point:
    xy = [num(v) for v in arr(raw)]
    if len(xy) != 2 or xy[0] is None or xy[1] is None:
        raise _bad(f"{what}: ждали [x, y]")
    return xy[0], xy[1]


def _parse_door(raw: Json) -> RefDoor:
    item = obj(raw)
    door_id = text(item.get("id"))
    if not door_id:
        raise _bad("у двери обязателен id")
    width = num(item.get("width_mm"))
    if width is None or width <= 0:
        raise _bad(f"дверь {door_id}: width_mm должен быть положительным числом")
    centers = tuple(_point(c, f"дверь {door_id}: centers_mm") for c in arr(item.get("centers_mm")))
    if not 1 <= len(centers) <= 2:
        raise _bad(f"дверь {door_id}: centers_mm — один или два центра")
    source = text(item.get("blade_source"))
    if source not in BLADE_SOURCES:
        raise _bad(f"дверь {door_id}: blade_source должен быть одним из {BLADE_SOURCES}")
    if (source == "ambiguous") != (len(centers) == 2):
        raise _bad(f"дверь {door_id}: два центра нужны только при blade_source=ambiguous")
    leaves = arr(item.get("leaves"))
    if not leaves:
        raise _bad(f"дверь {door_id}: leaves пуст")
    direction = vector(item.get("direction"))
    for leaf in leaves:
        hinge = _point(obj(leaf).get("hinge_mm"), f"дверь {door_id}: hinge_mm")
        end = vector(obj(leaf).get("blade_end_mm"))
        if direction is None and end and source != "ambiguous":
            direction = end[0] - hinge[0], end[1] - hinge[1]
    return RefDoor(
        id=door_id,
        width_mm=width,
        centers_mm=centers,
        block_center_mm=_point(item.get("block_center_mm"), f"дверь {door_id}: block_center_mm"),
        blade_source=source,
        leaves=len(leaves),
        host_id=text(item.get("host_id")),
        direction=direction,
    )


def parse_ref_raster(data: Json) -> RefRaster:
    root = obj(data)
    if root.get("schema") != SCHEMA:
        raise _bad(f"ожидалась схема {SCHEMA}, получено {root.get('schema')!r}")
    source = obj(root.get("source"))
    source_file, sha = text(source.get("file")), text(source.get("sha256"))
    if not source_file or not sha:
        raise _bad("source.file и source.sha256 обязательны")
    frame = obj(root.get("frame"))
    k = num(frame.get("mm_per_pt"))
    origin = [num(v) for v in arr(frame.get("origin_pdf_display_pt"))]
    if k is None or k <= 0:
        raise _bad("frame.mm_per_pt должен быть положительным числом")
    if len(origin) != 2 or origin[0] is None or origin[1] is None:
        raise _bad("frame.origin_pdf_display_pt — два числа")
    step = num(root.get("step_mm"))
    if step is None or step <= 0:
        raise _bad("step_mm должен быть положительным числом")
    types = tuple(_parse_type(t) for t in arr(root.get("types")))
    if not types:
        raise _bad("types пуст")
    if len({t.key for t in types}) != len(types):
        raise _bad("key типов повторяются")
    doors = tuple(_parse_door(d) for d in arr(root.get("doors")))
    if len({d.id for d in doors}) != len(doors):
        raise _bad("id дверей повторяются")
    return RefRaster(
        source_file=source_file,
        source_sha256=sha,
        mm_per_pt=k,
        origin_pt=(origin[0], origin[1]),
        step_mm=step,
        types=types,
        doors=doors,
    )


def load_ref_raster(path: Path) -> RefRaster:
    return parse_ref_raster(load_json(path))


def pt_to_mm(ref: RefRaster, x_pt: float, y_pt: float) -> tuple[float, float]:
    """Точка PDF (pt, ось y вниз) -> мм walls.json (ось y вверх)."""
    return (x_pt - ref.origin_pt[0]) * ref.mm_per_pt, (ref.origin_pt[1] - y_pt) * ref.mm_per_pt


def rows_to_json(rows: Rows) -> JsonObject:
    """Строки -> {"<j>": [[a, b], ...]} (для записи эталона и тестов)."""
    return {str(j): [[a, b] for a, b in iv] for j, iv in sorted(rows.items())}
