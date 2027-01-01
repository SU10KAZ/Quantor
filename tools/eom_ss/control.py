"""Контролёр построенного: ведомость против модели, связность, заполнение, места, строки.

python3 tools/eom_ss/control.py [--config private/<объект>/kontrol/object.json]
                                [--packages папка]
                                [--section 03] [--check L1] [--task задание.json] [--all]
                                [--uncovered] [--report файл] [--save-reference файл]
Код 0 — новых нарушений нет, 1 — есть, 2 — проверить не удалось.
Пишет только --report и --save-reference.
Проверки и номера правил — checks.json. Что относится к объекту (строка ведомости -> слой модели,
принятые отклонения) — в object.json вне git.
"""

from __future__ import annotations

import argparse
import fnmatch
import functools
import json
import math
import re
import sys
import zipfile
from collections import Counter, defaultdict
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import asdict, dataclass
from itertools import combinations, pairwise
from pathlib import Path
from typing import cast

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
Json = dict[str, object]
Pt = tuple[float, float, float]

RESERVE = 1.07  # ОБ-1
JOIN_MM = 2.0  # ПР-47
CHANGE_PCT = 0.1  # округление, а не правка
LOW_MM = 2000.0  # ОБ-3
GAP_MM = 200.0  # ПР-24
RUN_MM = 1000.0  # ПР-24: участки короче метра не считаются
CLIP_STEP_MM = ((20.0, 500.0), (25.0, 550.0), (32.0, 700.0), (math.inf, 1000.0))  # ОБ-6
FIRE_STEP_MM = 350.0  # огнестойкая линия, инструкция изготовителя крепежа
ENTRY_M = 1.2  # заход в лоток и выход из него
PARALLEL_SIN, CELL_MM = 0.087, 1000.0  # параллельны — в пределах 5°
LOOP_MM, LOOP_NEAR_MM, LOOP_STEP_MM = 8000.0, 700.0, 300.0
ENTRY_MM = 60.0  # ввод в щит: конец линии у самого корпуса
DEVICE_MM = 10.0  # допуск на условный габарит прибора
JOINT_MM = 150.0  # концы двух труб у одного прибора или коробки
PLATE_GAP_MM = 2000.0  # Р108: лоток стояка прерван у плиты, на кровле - ещё 0,5 м над покрытием
SLEEVE_ENDS_MM = 200.0  # Р108: от конца гильзы до лотка кабель идёт открыто
SLEEVE_SIDE_MM = 600.0  # пакет гильз стоит у своего лотка
PLATE_SLEEVE = re.compile(r"^GILZA-PL-")
BOX_WALL_MM = 75.0  # альбом «ТЕХСТРОНГ С»: стенка огнезащитного короба
BOX_TUBES = re.compile(r"внутри (\d+) труб\w*(?: Ø(\d+))?")  # состав короба без лотка (Р162)
UNITS_BASIS = {"geometry", "schedule", "rule", "norm", "assumption"}


Run = tuple[Pt, Pt, float, float, str]  # начало, конец, полуширина, полувысота, чей
Drop = tuple[Pt, Pt, float, float, str, Pt | None]  # отвес: ещё и открытая сторона стояка
Sleeve = tuple[Pt, float, float]  # середина вертикальной гильзы, полуширина, полудлина


class ControlError(Exception):
    """Проверить не удалось: нет входа или он не того вида."""


@dataclass(frozen=True)
class Finding:
    check: str
    package: str
    subject: str
    where: str
    have: str
    want: str
    size: float  # сколько: штук или процентов; по ней видно, выросло ли принятое
    worst: float = 0.0  # насколько плохо худшее место, мм или проценты сверх предела

    @property
    def key(self) -> str:
        return f"{self.check}|{self.package}|{self.subject}"


@dataclass
class View:
    key: str
    floors: list[str]
    lines: list[Json]
    elements: list[Json]
    products: dict[str, Json]


@dataclass
class Package:
    name: str
    rows: list[Json]
    questions: list[Json]
    views: list[View]


def as_list(value: object) -> list[Json]:
    return cast(list[Json], value) if isinstance(value, list) else []


def text(item: Json, key: str) -> str:
    value = item.get(key)
    return value if isinstance(value, str) else ""


def number(item: Json, key: str) -> float | None:
    value = item.get(key)
    return float(value) if isinstance(value, int | float) and not isinstance(value, bool) else None


def names(item: Json, key: str) -> list[str]:
    value = item.get(key)
    return [str(v) for v in value] if isinstance(value, list) else []


def points(line: Json) -> list[Pt]:
    raw = cast(list[list[float]], line["pts"])
    return [(float(p[0]), float(p[1]), float(p[2])) for p in raw]


def length_m(line: Json) -> float:
    pts = points(line)
    return sum(math.dist(a, b) for a, b in pairwise(pts)) / 1000


def floors_of(item: Json, view: View) -> list[str]:
    return names(item, "floors") or view.floors


def base_id(line: Json) -> str:
    """Линия разрезана на куски «E-1~1», «E-1~б», повторы листа — «@k»: общее имя без хвостов."""
    return re.sub(r"[~^].*$", "", text(line, "id").split("@")[0])


def load_json(path: Path) -> Json:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise ControlError(f"не читается {path}: {error}") from error
    if not isinstance(data, dict):
        raise ControlError(f"{path}: ожидался объект JSON")
    return cast(Json, data)


def read_package(path: Path) -> Package:
    try:
        with zipfile.ZipFile(path) as archive:
            inside = set(archive.namelist())
            rows = as_list(json.loads(archive.read("quantities.json"))["rows"])
            asked = (
                json.loads(archive.read("questions.json"))["rows"]
                if "questions.json" in inside
                else []
            )
            views = []
            for name in sorted(n for n in inside if n.startswith("views/")):
                v = json.loads(archive.read(name))
                goods = {text(p, "key"): p for p in as_list(v.get("products"))}
                for q in as_list(v["polylines"]):
                    if len(points(q)) < 2:
                        raise ValueError(f"линия {text(q, 'id')} без точек")
                views.append(
                    View(
                        v["view_key"],
                        v["floors"],
                        as_list(v["polylines"]),
                        as_list(v["elements"]),
                        goods,
                    )
                )
    except (OSError, LookupError, TypeError, ValueError, zipfile.BadZipFile) as error:
        raise ControlError(f"пакет {path.name} не читается: {error!r}") from error
    return Package(path.stem, rows, as_list(asked), views)


def building(package: str) -> str:
    return package.split("_")[0]


# ---------------------------------------------------------------- ведомость против модели


def row_rules(config: Json, check: str) -> list[Json]:
    return [r for r in as_list(config.get("lengths")) if r["check"] == check]


def upright(line: Json) -> bool:
    pts = points(line)
    return math.dist(pts[0][:2], pts[-1][:2]) < 100 and len({(p[0], p[1]) for p in pts}) == 1


def pick(lines: Iterable[tuple[Json, View]], rule: Json) -> Iterator[tuple[Json, View]]:
    layers, kinds = names(rule, "layers"), names(rule, "kinds")
    mark, not_mark = text(rule, "mark"), text(rule, "not_mark")
    width = number(rule, "w_mm")
    for line, view in lines:
        label = text(line, "mark")
        if text(line, "layer") not in layers or text(line, "kind") not in kinds:
            continue
        if (mark and not re.search(mark, label)) or (not_mark and re.search(not_mark, label)):
            continue
        if width is not None and number(line, "w_mm") != width:
            continue
        yield line, view


def check_lengths(check: str) -> Callable[[list[Package], Json], list[Finding]]:
    """Строка метров = (путь по модели + не нарисованное) × запас + разделка на линию."""

    def run(packages: list[Package], config: Json) -> list[Finding]:
        out = []
        for rule in row_rules(config, check):
            for pack in packages:
                if not fnmatch.fnmatch(pack.name, text(rule, "packages")):
                    continue
                rows = [r for r in pack.rows if re.search(text(rule, "row"), text(r, "code"))]
                rows = [r for r in rows if re.search(text(rule, "row_name"), text(r, "name"))]
                rows = [r for r in rows if re.search(text(rule, "row_group"), text(r, "group"))]
                picked = list(pick(((q, v) for v in pack.views for q in v.lines), rule))
                if not rows and not picked:
                    if pack.name not in names(rule, "absent"):
                        subject = text(rule, "name")
                        lack = "ни строки, ни линий"
                        out.append(
                            Finding(check, pack.name, subject, "система пропала", lack, "есть", 100)
                        )
                    continue
                if rule.get("vertical") is False:  # стояки этих линий лежат в лотке
                    picked = [(q, v) for q, v in picked if not upright(q)]
                metres = sum(length_m(q) * len(floors_of(q, v)) for q, v in picked)
                whole = {**rule, "kinds": names(rule, "lines_kinds") or names(rule, "kinds")}
                every = pick(((q, v) for v in pack.views for q in v.lines), whole)
                drawn = len({(v.key, base_id(q), f) for q, v in every for f in floors_of(q, v)})
                count = float(drawn)
                counted = text(rule, "lines_row")
                if counted:
                    total = sum(
                        number(r, "qty") or 0 for r in pack.rows if text(r, "code") == counted
                    )
                    count = total / (number(rule, "lines_divide") or 1)
                scale = count / drawn if drawn else 1.0
                extra = (number(rule, "undrawn_m") or 0) * count
                factor = number(rule, "factor")
                want = (metres * scale + extra) * (RESERVE if factor is None else factor)
                want += (number(rule, "per_line_m") or 0) * count
                have = sum(number(r, "qty") or 0 for r in rows)
                off = abs(have - want) / max(want, 1.0) * 100
                if text(rule, "mode") == "min" and have >= want:
                    continue
                if off > (number(rule, "tolerance_pct") or 2.0):
                    out.append(
                        Finding(
                            check,
                            pack.name,
                            text(rule, "name"),
                            ", ".join(text(r, "code") for r in rows) or "строки нет",
                            f"{have:.1f} м",
                            f"{want:.1f} м (по модели {metres:.1f} м, линий {count:.0f})",
                            round(off, 1),
                        )
                    )
        return out

    return run


def check_clips(packages: list[Package], _: Json) -> list[Finding]:
    out = []
    for pack in packages:
        model: dict[tuple[str, str], float] = defaultdict(float)
        for view in pack.views:
            for line in view.lines:
                found = re.fullmatch(r"clip\.([\d.]+)\.([pm])", text(line, "clip"))
                step = number(line, "clip_step_mm")
                if found and step:
                    pieces = length_m(line) * 1000 / step * len(floors_of(line, view))
                    model[(f"{float(found.group(1)):g}", found.group(2).upper())] += pieces
        rows = {
            (m.group(1), m.group(2)): number(r, "qty") or 0
            for r in pack.rows
            if (m := re.fullmatch(r"DERZH-([\d.]+)-([PM])", text(r, "code")))
        }
        whole = [r for r in pack.rows if re.search(r"^Держатель для трубы", text(r, "name"))]
        if whole and not rows:
            have, want = sum(number(r, "qty") or 0 for r in whole), sum(model.values())
            if abs(have - want) > 0.03 * want:
                codes = ", ".join(text(r, "code") for r in whole)
                off = round(abs(have - want) / max(want, 1.0) * 100, 1)
                out.append(
                    Finding(
                        "N1", pack.name, "все трубы", codes, f"{have:.0f} шт", f"{want:.0f} шт", off
                    )
                )
            continue
        for size in sorted(set(model) | (set(rows) if model else set())):
            have, want = rows.get(size, 0.0), model.get(size, 0.0)
            off = abs(have - want) / max(want, 1.0) * 100
            if off > 3 and abs(have - want) > 5:
                subject = f"Ø{size[0]} {'сталь' if size[1] == 'M' else 'пластик'}"
                out.append(
                    Finding(
                        "N1",
                        pack.name,
                        subject,
                        f"DERZH-{size[0]}-{size[1]}",
                        f"{have:.0f} шт",
                        f"{want:.0f} шт",
                        round(off, 1),
                    )
                )
    return out


def family(name: str, config: Json) -> str:
    """Одинаковые на модели приборы ведомость делит на строки по месту: сверять сумму."""
    for item in as_list(config.get("families")):
        if re.search(text(item, "row_name"), name):
            return text(item, "name")
    return name


def check_devices(packages: list[Package], config: Json) -> list[Finding]:
    out = []
    foreign = text(config, "foreign_marks")
    for pack in packages:
        counted = [r for r in pack.rows if text(r, "unit") in ("шт", "компл")]
        codes = sorted((text(r, "code") for r in counted), key=len, reverse=True)
        model: Counter[str] = Counter()
        stray: Counter[str] = Counter()
        for view in pack.views:
            for item in view.elements:
                product, mark = text(item, "product"), text(item, "mark")
                code = next((c for c in codes if product.startswith(f"dev.{c.lower()}")), None)
                if code:
                    model[code] += len(floors_of(item, view))
                elif text(item, "type") in ("terminal", "equipment") and not (
                    foreign and re.search(foreign, mark)
                ):
                    stray[re.split(r"[\d(]", mark)[0].strip() or "без марки"] += len(
                        floors_of(item, view)
                    )
        named: dict[str, float] = defaultdict(float)
        shown: dict[str, int] = defaultdict(int)
        first: dict[str, str] = {}
        for row in pack.rows:
            name, code = family(text(row, "name"), config), text(row, "code")
            named[name] += number(row, "qty") or 0
            shown[name] += model.get(code, 0)
            first.setdefault(name, code)
        for name, count in shown.items():
            if count and count != round(named[name]):
                more = "лишние на модели" if count > named[name] else "не показаны на модели"
                subject, size = f"{first[name]} {more}", abs(count - named[name])
                have = f"строка {named[name]:g}, на модели {count}"
                out.append(Finding("N2", pack.name, subject, name[:70], have, "поровну", size))
        for mark, count in stray.items():
            have = f"на модели {count}, строки нет"
            out.append(Finding("N2", pack.name, f"{mark} без строки", mark, have, "строка", count))
    return out


def check_apartments(packages: list[Package], config: Json) -> list[Finding]:
    counts: dict[str, dict[str, int]] = defaultdict(dict)
    for rule in as_list(config.get("apartments")):
        for pack in packages:
            if not fnmatch.fnmatch(pack.name, text(rule, "packages")):
                continue
            total = sum(
                len(floors_of(e, v))
                for v in pack.views
                for e in v.elements
                if re.search(text(rule, "mark"), text(e, "mark"))
            )
            counts[building(pack.name)][f"{pack.name}: {text(rule, 'name')}"] = total
    out = []
    for corp, found in sorted(counts.items()):
        if len(set(found.values())) > 1:
            spread = max(found.values()) - min(found.values())
            shown = "; ".join(f"{k} — {v}" for k, v in found.items())
            out.append(
                Finding("N3", corp, "квартиры", "расчёты корпуса", shown, "одно число", spread)
            )
    return out


# ---------------------------------------------------------------- геометрия


def to_segment(p: Pt, a: Pt, b: Pt) -> float:
    ab = (b[0] - a[0], b[1] - a[1], b[2] - a[2])
    size = ab[0] ** 2 + ab[1] ** 2 + ab[2] ** 2
    t = 0.0 if size == 0 else sum((p[i] - a[i]) * ab[i] for i in range(3)) / size
    t = min(1.0, max(0.0, t))
    return math.dist(p, (a[0] + ab[0] * t, a[1] + ab[1] * t, a[2] + ab[2] * t))


def to_line(p: Pt, pts: list[Pt]) -> float:
    return min((to_segment(p, a, b) for a, b in pairwise(pts)), default=math.inf)


def plate_sleeves(packages: list[Package]) -> dict[tuple[str, str], list[Sleeve]]:
    """Вертикальные гильзы плит по видам и этажам: линии одного стояка живут в разных пакетах."""
    out: dict[tuple[str, str], list[Sleeve]] = defaultdict(list)
    for pack in packages:
        for view in pack.views:
            for item in view.elements:
                if text(item, "type") != "sleeve" or not PLATE_SLEEVE.match(text(item, "mark")):
                    continue
                x, y, z = cast(list[float], item["pos"])
                half = (number(item, "w_mm") or 0) / 2, (number(item, "length_mm") or 0) / 2
                for floor in floors_of(item, view):
                    out[(view.key, floor)].append(((x, y, z), *half))
    return out


def over_plate(one: list[Pt], two: list[Pt], sleeves: list[Sleeve]) -> bool:
    """Лоток прерван у плиты: два отвесных конца друг над другом, между ними пакет гильз (Р108)."""

    def upright_ends(pts: list[Pt]) -> list[Pt]:
        """Концы, у которых крайний участок отвесный: стояк или подъём сборного лотка."""
        pairs = ((pts[0], pts[1]), (pts[-1], pts[-2])) if len(pts) > 1 else ()
        return [p for p, q in pairs if math.dist(p[:2], q[:2]) <= 1]

    for one_end in upright_ends(one):
        for two_end in upright_ends(two):
            a, b = sorted((one_end, two_end), key=lambda q: q[2])
            if not 0 < b[2] - a[2] <= PLATE_GAP_MM or math.dist(a[:2], b[:2]) > JOINT_MM:
                continue
            if any(
                math.dist(p[:2], a[:2]) <= SLEEVE_SIDE_MM
                and p[2] - half < b[2]
                and p[2] + half > a[2]
                for p, _, half in sleeves
            ):
                return True
    return False


def pieces_gap(pieces: list[list[Pt]], sleeves: Sequence[Sleeve] = ()) -> float:
    """Наибольший разрыв, который надо перешагнуть, чтобы собрать все куски линии вместе."""
    plates = list(sleeves)
    done, rest, worst = [pieces[0]], pieces[1:], 0.0
    while rest:
        gaps = [
            0.0
            if plates and any(over_plate(q, r, plates) for q in done)
            else min(
                min(to_line(end, q) for q in done for end in (r[0], r[-1])),
                min(to_line(end, r) for q in done for end in (q[0], q[-1])),
            )
            for r in rest
        ]
        index = gaps.index(min(gaps))
        worst = max(worst, gaps[index])
        done.append(rest.pop(index))
    return worst


def check_joins(packages: list[Package], _: Json) -> list[Finding]:
    out = []
    plates = plate_sleeves(packages)
    for pack in packages:
        bad: dict[str, list[tuple[float, str]]] = defaultdict(list)
        for view in pack.views:
            lines: dict[tuple[str, str, str], list[list[Pt]]] = defaultdict(list)
            risers: set[tuple[str, str, str]] = set()
            for line in view.lines:
                if "~" in text(line, "id"):
                    for floor in floors_of(line, view):
                        key = (text(line, "layer"), base_id(line), floor)
                        lines[key].append(points(line))
                        if text(line, "kind") in ("riser", "tray", "box"):
                            risers.add(key)
            for (layer, name, floor), pieces in lines.items():
                near = plates[(view.key, floor)] if (layer, name, floor) in risers else []
                gap = pieces_gap(pieces, near) if len(pieces) > 1 else 0.0
                if gap > JOIN_MM:
                    bad[layer].append((gap, f"{name}, этаж {floor}"))
        for layer, found in sorted(bad.items()):
            gap, name = max(found)
            out.append(
                Finding(
                    "G1",
                    pack.name,
                    layer,
                    f"хуже всего {name}",
                    f"разрывов {len(found)}, до {gap:.0f} мм",
                    "не больше 2 мм",
                    len(found),
                    round(gap, 1),
                )
            )
    return out


def outside(p: Pt, item: Json) -> float:
    pos, axis = (cast(list[float], item["pos"]), cast(list[float], item.get("axis") or [1, 0, 0]))
    w, d, h = (number(item, k) or 0 for k in ("w_mm", "length_mm", "h_mm"))
    dx, dy = (w, d) if abs(axis[0]) > abs(axis[1]) else (d, w)
    gaps = [max(0.0, abs(p[i] - pos[i]) - size / 2) for i, size in enumerate((dx, dy, h))]
    return math.hypot(*gaps)


def check_feeders(packages: list[Package], config: Json) -> list[Finding]:
    rule = cast(Json, config.get("feeders") or {})
    if not rule:
        return []
    feeders: dict[tuple[str, str], list[Json]] = defaultdict(list)
    panels: dict[tuple[str, str], list[Json]] = defaultdict(list)
    for pack in packages:
        for view in pack.views:
            if fnmatch.fnmatch(pack.name, text(rule, "feeder_packages")):
                for line in view.lines:
                    if text(line, "kind") == "leadin":
                        for floor in floors_of(line, view):
                            feeders[(building(pack.name), floor)].append(line)
            if fnmatch.fnmatch(pack.name, text(rule, "panel_packages")):
                for item in view.elements:
                    if re.search(text(rule, "panel_mark"), text(item, "mark")):
                        for floor in floors_of(item, view):
                            panels[(building(pack.name), floor)].append(item)
    out = []
    for (corp, floor), items in sorted(panels.items()):
        for item in items:
            got = sum(outside(points(q)[-1], item) <= 30 for q in feeders[(corp, floor)])
            if got != 1:
                out.append(
                    Finding(
                        "G2",
                        corp,
                        f"{text(item, 'mark')} этаж {floor}",
                        text(item, "id"),
                        f"отпаек {got}",
                        "одна",
                        abs(got - 1),
                    )
                )
    return out


def loop_mm(pts: list[Pt]) -> float:
    dense: list[Pt] = []
    path: list[float] = []
    run = 0.0
    for a, b in pairwise(pts):
        d = math.dist(a, b)
        n = max(1, int(d // LOOP_STEP_MM))
        for k in range(n):
            dense.append(
                (
                    a[0] + (b[0] - a[0]) * k / n,
                    a[1] + (b[1] - a[1]) * k / n,
                    a[2] + (b[2] - a[2]) * k / n,
                )
            )
            path.append(run + d * k / n)
        run += d
    dense.append(pts[-1])
    path.append(run)
    cells: dict[tuple[int, int], list[int]] = defaultdict(list)
    best = 0.0
    for i, p in enumerate(dense):
        cx, cy = int(p[0] // LOOP_NEAR_MM), int(p[1] // LOOP_NEAR_MM)
        for x in (cx - 1, cx, cx + 1):
            for y in (cy - 1, cy, cy + 1):
                for j in cells[(x, y)]:
                    q = dense[j]
                    if (
                        path[i] - path[j] > max(LOOP_MM, best)
                        and math.dist(p[:2], q[:2]) < LOOP_NEAR_MM
                        and abs(p[2] - q[2]) < LOOP_NEAR_MM
                    ):
                        best = path[i] - path[j]
        cells[(cx, cy)].append(i)
    return best


def check_loops(packages: list[Package], config: Json) -> list[Finding]:
    """Только линии «от точки к точке»: кольцо сигнализации и шина возвращаются по замыслу."""
    layers = names(config, "loop_layers")
    out = []
    for pack in packages:
        bad: dict[str, list[tuple[float, str]]] = defaultdict(list)
        for view in pack.views:
            for line in view.lines:
                pts = points(line)
                if (
                    text(line, "layer") not in layers
                    or text(line, "kind") == "riser"
                    or len(pts) < 4
                ):
                    continue
                loop = loop_mm(pts)
                if loop:
                    bad[text(line, "layer")].append(
                        (loop, f"{text(line, 'id')}, этажи {'/'.join(floors_of(line, view)[:3])}")
                    )
        for layer, found in sorted(bad.items()):
            loop, name = max(found)
            out.append(
                Finding(
                    "G3",
                    pack.name,
                    layer,
                    f"длиннее всего {name}",
                    f"петель {len(found)}, до {loop / 1000:.1f} м",
                    "нет",
                    len(found),
                )
            )
    return out


def real_fill(line: Json, products: dict[str, Json]) -> float | None:
    """Заполнение по списку кабелей: сечение по наружному диаметру к сечению лотка, %."""
    tray = products.get(text(line, "product"), {})
    width = number(tray, "w_mm") or number(line, "w_mm")
    height = number(tray, "h_mm") or number(line, "h_mm")
    area = 0.0
    for item in as_list(line.get("contents")):
        size = number(products.get(text(item, "product"), {}), "od_mm")
        if size:
            area += math.pi / 4 * size**2 * (number(item, "count") or 0)
    return area / (width * height) * 100 if width and height and area else None


def check_fill(packages: list[Package], config: Json) -> list[Finding]:
    common = number(config, "fill_limit_pct") or 40.0
    out = []
    for pack in packages:
        empty: list[str] = []
        over: list[tuple[float, str]] = []
        wrong: list[tuple[float, str]] = []
        for view in pack.views:
            for line in view.lines:
                if text(line, "kind") not in ("tray", "riser"):
                    continue
                name, fill = text(line, "id"), number(line, "fill_pct")
                real = real_fill(line, view.products)
                if not fill or real is None:
                    empty.append(name)
                    continue
                limit = number(line, "fill_limit_pct") or common
                if max(fill, real) > limit:
                    over.append((max(fill, real) - limit, name))
                if abs(fill - real) > max(0.5, 0.1 * real):
                    wrong.append(
                        (abs(fill - real), f"{name}: записано {fill:g} %, по кабелям {real:.1f} %")
                    )
        if empty:
            n, shown = len(empty), ", ".join(sorted(set(empty))[:4])
            have = f"лотков без списка кабелей или заполнения {n}"
            out.append(Finding("G4", pack.name, "не посчитано", shown, have, "у каждого", n))
        if over:
            n, (most, name) = len(over), max(over)
            have = f"лотков {n}, выше предела на {most:.0f} %"
            out.append(
                Finding("G4", pack.name, "выше предела", name, have, "не выше", n, round(most, 1))
            )
        if wrong:
            n, (most, name) = len(wrong), max(wrong)
            have = f"не сходится у {n}"
            out.append(
                Finding(
                    "G4", pack.name, "не по кабелям", name, have, "по списку", n, round(most, 1)
                )
            )
    return out


def check_low(packages: list[Package], _: Json) -> list[Finding]:
    out = []
    for pack in packages:
        bad: list[tuple[float, str]] = []
        for view in pack.views:
            for line in view.lines:
                if text(line, "kind") not in ("tray", "box"):
                    continue
                half = (number(line, "h_mm") or 0) / 2
                lows = [
                    min(a[2], b[2]) - half
                    for a, b in pairwise(points(line))
                    if math.dist(a[:2], b[:2]) > 100
                ]
                if lows and min(lows) < LOW_MM:
                    bad.append((min(lows), text(line, "id")))
        if bad:
            n, (low, name) = len(bad), min(bad)
            have = f"ниже предела {n}, низ {low:.0f} мм"
            where = "низ лотков и коробов"
            out.append(
                Finding("G5", pack.name, where, name, have, "2000 мм", n, round(LOW_MM - low))
            )
    return out


def half_height(line: Json) -> tuple[float, float]:
    round_mm = number(line, "dn_mm")
    if round_mm:
        return round_mm / 2, round_mm / 2
    return (number(line, "w_mm") or 0) / 2, (number(line, "h_mm") or 0) / 2


def opening(line: Json) -> Pt | None:
    """Куда смотрит открытая сторона стояка, единичный вектор в плане."""
    raw = line.get("up")
    if text(line, "kind") != "riser" or not isinstance(raw, list) or len(raw) != 3:
        return None
    size = math.hypot(raw[0], raw[1])
    return (raw[0] / size, raw[1] / size, 0.0) if size else None


def side_by_side(one: Run, two: Run) -> tuple[float, float]:
    """(длина совместного хода, просвет в свету) двух горизонтальных участков любого направления.

    Просвет - наименьший там, где участки идут рядом: у косого хода дальний конец не в счёт."""
    (a, b, w1, h1, _), (c, d, w2, h2, _) = one, two
    size = math.dist(a[:2], b[:2])
    ux, uy = (b[0] - a[0]) / size, (b[1] - a[1]) / size
    other = math.dist(c[:2], d[:2])
    if abs((d[0] - c[0]) * uy - (d[1] - c[1]) * ux) / other > PARALLEL_SIN:
        return 0.0, math.inf
    (t0, s0), (t1, s1) = (
        ((p[0] - a[0]) * ux + (p[1] - a[1]) * uy, (p[0] - a[0]) * uy - (p[1] - a[1]) * ux)
        for p in (c, d)
    )
    low, high = max(0.0, min(t0, t1)), min(size, max(t0, t1))
    if high <= low:
        return high - low, math.inf
    ends = [s0 + (s1 - s0) * (t - t0) / (t1 - t0) for t in (low, high)]
    apart = 0.0 if ends[0] * ends[1] < 0 else min(abs(s) for s in ends)
    return high - low, math.hypot(max(0.0, apart - w1 - w2), max(0.0, abs(a[2] - c[2]) - h1 - h2))


def drops_apart(one: Drop, two: Drop) -> tuple[float, float]:
    """(длина совместного хода, просвет в плане) двух отвесов: трубы - круг, стояк - по открытой
    стороне; сторона не названа - по большей."""
    run = min(max(one[0][2], one[1][2]), max(two[0][2], two[1][2])) - max(
        min(one[0][2], one[1][2]), min(two[0][2], two[1][2])
    )
    dx, dy = two[0][0] - one[0][0], two[0][1] - one[0][1]
    size = math.hypot(dx, dy)
    if not size:
        return run, 0.0
    reach = 0.0
    for _, _, half_w, half_h, _, up in (one, two):
        if up is None:
            reach += max(half_w, half_h)
            continue
        side, out = abs(dy * up[0] - dx * up[1]) / size, abs(dx * up[0] + dy * up[1]) / size
        reach += min(half_w / max(side, 1e-9), half_h / max(out, 1e-9))
    return run, max(0.0, size - reach)


def is_power(line: Json, cable: str) -> bool:
    """Силовая линия: слой электрики или силовой кабель в слое слаботочки (220 В приборам)."""
    if text(line, "layer").startswith("T-EOM"):
        return True
    found = {text(c, "product") for c in as_list(line.get("contents"))}
    if text(line, "kind") == "cable":
        found.add(text(line, "product"))
    found.discard("")
    return bool(cable and found) and all(re.search(cable, name) for name in found)


def cells_of(run: Run, reach: float) -> set[tuple[int, int]]:
    a, b = run[0], run[1]
    n = max(1, int(math.dist(a[:2], b[:2]) // (CELL_MM / 2)))
    out = set()
    for k in range(n + 1):
        x, y = a[0] + (b[0] - a[0]) * k / n, a[1] + (b[1] - a[1]) * k / n
        for dx in (-reach, 0.0, reach):
            for dy in (-reach, 0.0, reach):
                out.add((int((x + dx) // CELL_MM), int((y + dy) // CELL_MM)))
    return out


def check_gap(packages: list[Package], config: Json) -> list[Finding]:
    """Силовая и слаботочная линии рядом дольше метра: просвет не меньше предела."""
    free, limit = text(config, "gap_free_mark"), number(config, "gap_mm") or GAP_MM
    cable = text(config, "power_cable")
    runs: dict[tuple[str, str], tuple[list[Drop], list[Drop]]] = defaultdict(lambda: ([], []))
    for pack in packages:
        for view in pack.views:
            for line in view.lines:
                layer = text(line, "layer")
                if layer == "T-EOM-MZ":  # молниезащита не силовая линия
                    continue
                power = is_power(line, cable)
                if text(line, "kind") not in ("cable", "pipe", "tray", "riser"):
                    continue
                if free and not power and re.search(free, text(line, "mark")):
                    continue
                width, height = half_height(line)
                for a, b in pairwise(points(line)):
                    flat, drop = abs(a[2] - b[2]) <= 1, math.dist(a[:2], b[:2]) <= 1
                    if (flat or drop) and math.dist(a, b) >= RUN_MM:
                        name = f"{pack.name}/{text(line, 'id')}"
                        run: Drop = (a, b, width, height, name, opening(line))
                        for floor in floors_of(line, view):
                            runs[(view.key, floor)][0 if power else 1].append(run)
    worst: dict[tuple[str, str], tuple[int, float, str]] = {}
    for (_, floor), (powers, signals) in runs.items():
        grid: dict[tuple[int, int], list[int]] = defaultdict(list)
        for i, run in enumerate(powers):
            for cell in cells_of(run[:5], max(run[2], run[3])):
                grid[cell].append(i)
        for signal in signals:
            reach = limit + max(signal[2], signal[3])
            near = {i for cell in cells_of(signal[:5], reach) for i in grid.get(cell, ())}
            for i in near:
                stands = [abs(r[0][2] - r[1][2]) > 1 for r in (powers[i], signal)]
                if stands[0] != stands[1]:
                    continue
                together, gap = (
                    drops_apart(powers[i], signal)
                    if stands[0]
                    else side_by_side(powers[i][:5], signal[:5])
                )
                if together <= RUN_MM or gap >= limit - 1:
                    continue
                one, two = powers[i][4], signal[4]
                first, second = one.split("/")[0], two.split("/")[0]
                same = building(first) == building(second)
                key = (building(first) if same else "общие", f"{first} и {second}")
                n, low, name = worst.get(key, (0, math.inf, ""))
                shown = f"{one} и {two}, этаж {floor}" if gap < low else name
                worst[key] = (n + 1, min(low, gap), shown)
    return [
        Finding(
            "G6",
            corp,
            pair,
            name,
            f"участков {n}, в свету от {low:.0f} мм",
            f"{limit:.0f} мм",
            n,
            round(limit - low),
        )
        for (corp, pair), (n, low, name) in sorted(worst.items())
    ]


Tray = tuple[Pt, Pt, float, float]  # участок оси, полуширина, полувысота
Grid = dict[tuple[int, int], list[Tray]]
SPARE_MM = 160.0  # кабель входит в лоток сбоку и лежит до 150 мм над осью


def tray_grid(trays: list[Tray]) -> Grid:
    grid: Grid = defaultdict(list)
    for a, b, half_w, half_h in trays:
        reach = max(half_w, half_h) + SPARE_MM
        for x in range(
            int((min(a[0], b[0]) - reach) // CELL_MM), int((max(a[0], b[0]) + reach) // CELL_MM) + 1
        ):
            for y in range(
                int((min(a[1], b[1]) - reach) // CELL_MM),
                int((max(a[1], b[1]) + reach) // CELL_MM) + 1,
            ):
                grid[(x, y)].append((a, b, half_w, half_h))
    return grid


def inside_tray(p: Pt, tray: Tray, spare: float) -> bool:
    """Точка в габарите участка лотка: горизонтального под любым углом или вертикального."""
    a, b, half_w, half_h = tray
    flat = math.hypot(b[0] - a[0], b[1] - a[1])
    low, high = min(a[2], b[2]), max(a[2], b[2])
    if flat < abs(a[2] - b[2]):  # стояк: в плане квадрат по большей стороне
        reach = max(half_w, half_h) + spare
        t = min(1.0, max(0.0, (p[2] - a[2]) / (b[2] - a[2])))  # крутой подъём уходит вбок
        x, y = a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t
        beside = abs(p[0] - x) <= reach and abs(p[1] - y) <= reach
        return beside and low - spare <= p[2] <= high + spare
    if flat == 0 or not low - half_h - spare <= p[2] <= high + half_h + spare:
        return False
    along = ((p[0] - a[0]) * (b[0] - a[0]) + (p[1] - a[1]) * (b[1] - a[1])) / flat
    aside = abs((p[0] - a[0]) * (b[1] - a[1]) - (p[1] - a[1]) * (b[0] - a[0])) / flat
    return aside <= half_w + spare and -spare <= along <= flat + spare


def inside_turned(p: Pt, tray: Tray, up: Pt) -> bool:
    """Точка в стояке, повёрнутом по открытой стороне: полуширина поперёк неё, полувысота вдоль."""
    a, b, half_w, half_h = tray
    size = math.hypot(up[0], up[1])
    out = ((p[0] - a[0]) * up[0] + (p[1] - a[1]) * up[1]) / size
    side = ((p[1] - a[1]) * up[0] - (p[0] - a[0]) * up[1]) / size
    return min(a[2], b[2]) <= p[2] <= max(a[2], b[2]) and abs(side) <= half_w and abs(out) <= half_h


def in_sleeve(p: Pt, sleeves: list[Sleeve]) -> bool:
    """Точка в гильзе плиты или на открытом ходе от её конца до лотка (Р108)."""
    return any(
        abs(p[2] - at[2]) <= half + SLEEVE_ENDS_MM
        and math.dist(p[:2], at[:2]) <= (wide if abs(p[2] - at[2]) <= half else SLEEVE_SIDE_MM)
        for at, wide, half in sleeves
    )


def outside_m(
    pts: list[Pt],
    grid: Grid,
    spare: float,
    turned: dict[Tray, Pt] | None = None,
    laid: Callable[[Pt, Pt, Pt], bool] | None = None,
) -> tuple[float, float]:
    """(метры вне лотков, метры внутри) с шагом 100 мм; turned — стояки с известным поворотом;
    laid(точка, начало, конец участка) — проложено без лотка: гильза плиты, спуск в панель."""
    out = into = 0.0
    turned = turned or {}
    for a, b in pairwise(pts):
        size = math.dist(a, b)
        n = max(1, round(size / 100))
        for k in range(n):
            t = (k + 0.5) / n
            p = (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t)
            near = grid.get((int(p[0] // CELL_MM), int(p[1] // CELL_MM)), ())
            if any(
                inside_turned(p, tray, turned[tray])
                if tray in turned
                else inside_tray(p, tray, spare)
                for tray in near
            ):
                into += size / n
            elif laid is None or not laid(p, a, b):
                out += size / n
    return out / 1000, into / 1000


def over_board(p: Pt, board: Board) -> bool:
    """Точка над крышкой панели: открытый спуск от лотка (Р129), крепление смотрят отдельно."""
    x, y, z = board.local(p)
    inside = abs(x) <= board.half[0] + SPARE_MM and abs(y) <= board.half[1] + SPARE_MM
    return inside and z >= board.half[2] - ENTRY_MM


def check_laying(packages: list[Package], config: Json) -> list[Finding]:
    """Кабель «в лотке» лежит в лотке, труба — вне его: иначе труба посчитана не там."""
    trays: dict[tuple[str, str], list[Tray]] = defaultdict(list)
    turned: dict[Tray, Pt] = {}
    for pack in packages:
        for view in pack.views:
            for line in view.lines:
                if text(line, "kind") in ("tray", "riser"):
                    half = half_height(line)
                    up = opening(line)
                    for a, b in pairwise(points(line)):
                        for floor in floors_of(line, view):
                            trays[(view.key, floor)].append((a, b, *half))
                        if up and a[:2] == b[:2]:
                            turned[(a, b, *half)] = up
    grids = {key: tray_grid(found) for key, found in trays.items()}
    plates = plate_sleeves(packages)
    panels = board_boxes(packages)
    drop_mark = text(config, "drop_marks")
    out = []
    for pack in packages:
        bare: dict[str, list[tuple[float, str]]] = defaultdict(list)
        double: dict[str, list[tuple[float, str]]] = defaultdict(list)
        loose: dict[str, list[tuple[float, str]]] = defaultdict(list)
        for view in pack.views:
            for line in view.lines:
                kind, layer = text(line, "kind"), text(line, "layer")
                bare_ok = text(config, "open_laying")
                if "скоб" in text(line, "laid_in"):  # открыто на скобах — только где это разрешено
                    if not (bare_ok and re.search(bare_ok, f"{pack.name} {layer}")):
                        places = floors_of(line, view)
                        loose[layer].append((length_m(line) * len(places), text(line, "id")))
                    continue
                if not (kind == "pipe" or (kind == "cable" and text(line, "laid_in"))):
                    continue
                places = floors_of(line, view)
                near = grids.get((view.key, places[0]), {})
                sleeves = plates.get((view.key, places[0]), [])
                boards = [
                    b
                    for b in panels.get((view.key, places[0]), [])
                    if drop_mark and re.search(drop_mark, b.mark)
                ]

                def laid(
                    p: Pt, a: Pt, b: Pt, holes: list[Sleeve] = sleeves, tops: list[Board] = boards
                ) -> bool:
                    return in_sleeve(p, holes) or (
                        abs(a[2] - b[2]) > math.dist(a[:2], b[:2])
                        and any(over_board(p, board) for board in tops)
                    )

                outer, inner = outside_m(
                    points(line),
                    near,
                    SPARE_MM if kind == "cable" else 0.0,
                    turned if kind == "pipe" else None,
                    laid if kind == "cable" else None,
                )
                if kind == "cable" and outer > ENTRY_M:
                    bare[layer].append((outer * len(places), text(line, "id")))
                if kind == "pipe" and inner > ENTRY_M:
                    double[layer].append((inner * len(places), text(line, "id")))
        for title, want, groups in (
            ("кабель вне лотка без трубы", "в трубе", bare),
            ("труба внутри лотка", "кабель без трубы", double),
            ("кабель открыто на скобах", "в лотке или в трубе", loose),
        ):
            for layer, found in sorted(groups.items()):
                metres, (most, name) = sum(m for m, _ in found), max(found)
                have = f"{metres:.0f} м, линий {len(found)}"
                subject = f"{layer} {title}"
                out.append(
                    Finding(
                        "G8", pack.name, subject, name, have, want, round(metres, 1), round(most, 1)
                    )
                )
    return out


@dataclass(frozen=True)
class Body:
    """Линия с габаритом: труба, лоток, стояк, короб."""

    unit: str
    name: str
    kind: str
    pts: tuple[Pt, ...]
    half_w: float
    half_h: float
    up: Pt | None = None  # стояк: куда смотрит открытая сторона
    part: bool = False  # перегородка внутри общего короба (Р107)
    holds: frozenset[str] = frozenset()  # короб: линии, названные в его составе
    tubes: tuple[int, float] | None = None  # короб: сколько труб внутри и какого диаметра

    def __hash__(self) -> int:  # точек много, а тело сравнивают только с самим собой
        return hash((self.unit, self.name, self.pts[0], self.pts[-1]))


def nearest(a: Pt, b: Pt, c: Pt, d: Pt) -> tuple[float, Pt]:
    """Расстояние между отрезками и точка первого, где оно наименьшее."""
    u, v, w = ([q[i] - p[i] for i in range(3)] for p, q in ((a, b), (c, d), (c, a)))
    uu, uv, vv = (
        sum(p * q for p, q in zip(m, n, strict=True)) for m, n in ((u, u), (u, v), (v, v))
    )
    uw, vw = (sum(p * q for p, q in zip(m, w, strict=True)) for m in (u, v))
    det = uu * vv - uv * uv
    s = min(1.0, max(0.0, (uv * vw - vv * uw) / det)) if det > 1e-6 * uu * vv else 0.0
    t = min(1.0, max(0.0, (uv * s + vw) / vv)) if vv else 0.0
    s = min(1.0, max(0.0, (uv * t - uw) / uu)) if uu else 0.0
    p = (a[0] + u[0] * s, a[1] + u[1] * s, a[2] + u[2] * s)
    return math.dist(p, (c[0] + v[0] * t, c[1] + v[1] * t, c[2] + v[2] * t)), p


def away(a: Pt, b: Pt, c: Pt, d: Pt, touch: float, ends: tuple[Pt, ...]) -> Pt | None:
    """Точка первого отрезка внутри второго вдали от концов обеих труб."""
    n = max(1, round(math.dist(a, b) / 25))
    for k in range(n + 1):
        t = k / n
        p = (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t)
        if to_segment(p, c, d) < touch and all(math.dist(p, end) >= JOINT_MM for end in ends):
            return p
    return None


@functools.cache
def spans(body: Body) -> list[tuple[Pt, Pt, tuple[float, ...]]]:
    """Куски линии с габаритом без толщины: наименьшие и наибольшие x, y, z."""
    return [
        (a, b, tuple(f(a[i], b[i]) for i in range(3) for f in (min, max)))
        for a, b in pairwise(body.pts)
    ]


def inside_riser(p: Pt, a: Pt, b: Pt, riser: Body, spare: float) -> bool:
    """Точка в теле отдельного стояка, повёрнутого по открытой стороне."""
    x, y = riser.up[:2] if riser.up else (1.0, 0.0)
    out, side = (p[0] - a[0]) * x + (p[1] - a[1]) * y, (p[1] - a[1]) * x - (p[0] - a[0]) * y
    return (
        min(a[2], b[2]) - spare <= p[2] <= max(a[2], b[2]) + spare
        and abs(side) <= riser.half_w - JOIN_MM + spare
        and abs(out) <= riser.half_h - JOIN_MM + spare
    )


def clash(one: Body, two: Body) -> Pt | None:
    """Место, где тела прошли друг сквозь друга; ввод в лоток и общий прибор не в счёт."""
    if apart(one, two):
        return None
    if one.kind != "pipe":
        one, two = two, one
    both = one.kind == two.kind == "pipe"
    if not both:
        for body, other in ((one, two), (two, one)):
            if other.kind == "pipe":
                continue
            trays = [(a, b, other.half_w, other.half_h) for a, b in pairwise(other.pts)]
            ends = (body.pts[0], body.pts[-1])
            if any(inside_tray(p, tray, SPARE_MM) for p in ends for tray in trays):
                return None  # ввод трубы, стык лотков, выход на стояк
    reach = one.half_w + two.half_w + one.half_h + two.half_h
    all_x, all_y = [p[0] for p in two.pts], [p[1] for p in two.pts]
    left, right = min(all_x) - reach, max(all_x) + reach
    front, back = min(all_y) - reach, max(all_y) + reach
    for a, b, (x0, x1, y0, y1, z0, z1) in spans(one):
        if x1 < left or x0 > right or y1 < front or y0 > back:
            continue
        for c, d, (u0, u1, v0, v1, w0, w1) in spans(two):
            if (
                x1 + reach < u0
                or u1 + reach < x0
                or y1 + reach < v0
                or v1 + reach < y0
                or z1 + reach < w0
                or w1 + reach < z0
            ):
                continue
            if both:
                far, p = nearest(a, b, c, d)
                touch = one.half_w + two.half_w - JOIN_MM
                if far >= touch:
                    continue
                tips = (one.pts[0], one.pts[-1], two.pts[0], two.pts[-1])
                if any(math.dist(p, end) < JOINT_MM for end in tips[:2]) and any(
                    math.dist(p, end) < JOINT_MM for end in tips[2:]
                ):  # общий прибор; но дальше от него труба в трубе лежать не должна
                    spot = away(a, b, c, d, touch, tips)
                    if spot is None:
                        continue
                    p = spot
                return p
            wide = (c, d, two.half_w - JOIN_MM, two.half_h - JOIN_MM)
            flat = one.half_w if one.kind == "pipe" else 0.0
            n = max(1, round(math.dist(a, b) / 25))
            for k in range(n + 1):
                t = k / n
                p = (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, a[2] + (b[2] - a[2]) * t)
                q: Pt = p
                level = abs(c[2] - d[2]) <= 1 and abs(a[2] - b[2]) <= 1
                if level and abs(q[2] - c[2]) >= one.half_h + two.half_h - JOIN_MM:
                    break
                if level:
                    q = (q[0], q[1], c[2])
                if two.up and c[:2] == d[:2]:
                    if inside_riser(p, c, d, two, max(flat - 1, 0.0)):
                        return p
                elif inside_tray(q, wide, 0.0) or (flat and inside_tray(q, wide, flat - 1)):
                    return p
    return None


Frame = tuple[Pt, tuple[Pt, Pt, Pt], Pt]  # середина куска, его оси, половины размеров


@functools.cache
def frames(body: Body) -> list[Frame]:
    """Куски лотка, стояка или короба как прямоугольные тела."""
    out: list[Frame] = []
    parts = [(a, b) for a, b in pairwise(body.pts) if math.dist(a, b) > 1]
    flats = [(a, b) for a, b in parts if math.dist(a[:2], b[:2]) > 1]
    for a, b in parts:
        size, flat = math.dist(a, b), math.dist(a[:2], b[:2])
        u: Pt = ((b[0] - a[0]) / size, (b[1] - a[1]) / size, (b[2] - a[2]) / size)
        wide, high = body.half_w - JOIN_MM, body.half_h - JOIN_MM
        if flat > 1:
            w: Pt = (-(b[1] - a[1]) / flat, (b[0] - a[0]) / flat, 0.0)
        elif flats:  # спуск стоит так же, как лоток до него
            c, d = min(flats, key=lambda q: min(math.dist(p, r) for p in q for r in (a, b)))
            run = math.dist(c[:2], d[:2])
            w = (-(d[1] - c[1]) / run, (d[0] - c[0]) / run, 0.0)
        elif body.up:  # отдельный стояк: высота борта - вдоль открытой стороны
            w = (-body.up[1], body.up[0], 0.0)
        else:  # поворот не записан - квадрат по большей стороне
            w, high = (1.0, 0.0, 0.0), wide
        h: Pt = (u[1] * w[2] - u[2] * w[1], u[2] * w[0] - u[0] * w[2], u[0] * w[1] - u[1] * w[0])
        middle: Pt = ((a[0] + b[0]) / 2, (a[1] + b[1]) / 2, (a[2] + b[2]) / 2)
        out.append((middle, (u, w, h), (size / 2, max(wide, 1.0), max(high, 1.0))))
    return out


def solid(one: Frame, two: Frame) -> bool:
    """Два прямоугольных тела вошли друг в друга: разделяющей плоскости нет."""
    gap = [two[0][i] - one[0][i] for i in range(3)]
    crossed = [
        (p[1] * q[2] - p[2] * q[1], p[2] * q[0] - p[0] * q[2], p[0] * q[1] - p[1] * q[0])
        for p in one[1]
        for q in two[1]
    ]
    for n in (*one[1], *two[1], *crossed):
        size = math.hypot(*n)
        if size < 1e-3:
            continue
        reach = sum(
            half * abs(sum(x * y for x, y in zip(n, axis, strict=True)))
            for body in (one, two)
            for axis, half in zip(body[1], body[2], strict=True)
        )
        if abs(sum(x * y for x, y in zip(n, gap, strict=True))) >= reach:
            return False
    return True


@functools.cache
def whole(body: Body) -> tuple[float, ...]:
    """Габарит всей линии без толщины: наименьшие и наибольшие x, y, z."""
    return tuple(f(p[i] for p in body.pts) for i in range(3) for f in (min, max))


def apart(one: Body, two: Body) -> bool:
    """Габариты линий целиком в стороне друг от друга."""
    reach = one.half_w + one.half_h + two.half_w + two.half_h
    a, b = whole(one), whole(two)
    return any(a[i + 1] + reach < b[i] or b[i + 1] + reach < a[i] for i in (0, 2, 4))


def clash_solid(one: Body, two: Body) -> Pt | None:
    """Лоток, стояк или короб вошёл в тело чужого; стык концом в чужое тело не в счёт."""
    if apart(one, two):
        return None
    ends = []
    for body, other in ((one, two), (two, one)):
        trays = [(a, b, other.half_w, other.half_h) for a, b in pairwise(other.pts)]
        near = body.half_w + other.half_w + JOINT_MM
        ends += [
            (p, near)
            for p in (body.pts[0], body.pts[-1])
            if any(inside_tray(p, tray, SPARE_MM) for tray in trays)
        ]
    second = frames(two)
    for first in frames(one):
        for near_part in second:
            far = math.hypot(*first[2]) + math.hypot(*near_part[2])
            if math.dist(first[0], near_part[0]) > far or not solid(first, near_part):
                continue
            steps = max(1, round(first[2][0] * 2 / 100))
            for k in range(steps):  # ломтиками по длине: тела могут идти вместе
                shift = first[2][0] * ((2 * k + 1) / steps - 1)
                (x, y, z), (u, _w, _h) = first[0], first[1]
                p: Pt = (x + u[0] * shift, y + u[1] * shift, z + u[2] * shift)
                slab = (first[2][0] / steps, first[2][1], first[2][2])
                if all(math.dist(p, end) > near for end, near in ends) and solid(
                    (p, first[1], slab), near_part
                ):
                    return p
    return None


def boxed(tray: Body, box: Body) -> bool:
    """Огнезащитный короб надет на этот лоток: идут вместе, и лоток весь внутри короба."""
    inner = tray.kind in ("tray", "riser") or tray.part
    if box.kind != "box" or box.part or not inner or tray.unit != box.unit:
        return False  # лоток другого пакета в этом коробе - чужой
    if apart(tray, box):
        return False
    wide, high = box.half_w - tray.half_w + JOIN_MM, box.half_h - tray.half_h + JOIN_MM
    for a, b in pairwise(tray.pts):
        for c, d in pairwise(box.pts):
            u, v = ([q[i] - p[i] for i in range(3)] for p, q in ((a, b), (c, d)))
            size = math.hypot(*u) * math.hypot(*v)
            if not size or abs(sum(p * q for p, q in zip(u, v, strict=True))) < 0.985 * size:
                continue
            _, p = nearest(c, d, a, b)
            far, q = nearest(a, b, p, p)
            aside, over = math.dist(p[:2], q[:2]), abs(p[2] - q[2])
            if abs(v[2]) > math.hypot(v[0], v[1]):  # стояк: короб и лоток могут стоять боком
                if far <= max(wide, high):
                    return True
            elif aside <= wide and over <= high:
                return True
    return False


def tubes_of(line: Json) -> tuple[int, float] | None:
    """Пометка короба о трубах: «внутри 6 труб Ø25 в держателях»."""
    found = BOX_TUBES.search(text(line, "note")) if text(line, "kind") == "box" else None
    return (int(found[1]), float(found[2] or 0)) if found else None


def enclosed(pipe: Body, box: Body) -> bool:
    """Труба того же пакета идёт в просвете короба с пометкой о трубах: входит через торцы и нигде
    не задевает стенку. Верхней стенки нет: короб крепится к перекрытию."""
    if box.tubes is None or pipe.kind != "pipe" or pipe.unit != box.unit or apart(pipe, box):
        return False
    r, inside = pipe.half_w, False
    for a, b in pairwise(pipe.pts):
        steps = max(1, math.ceil(math.dist(a, b) / 10))
        for k in range(steps + 1):
            p = [a[i] + (b[i] - a[i]) * k / steps for i in range(3)]
            clear = hit = False
            for middle, (u, w, h), (length, wide, high) in frames(box):
                gap = [p[i] - middle[i] for i in range(3)]
                along, side, up = (sum(gap[i] * n[i] for i in range(3)) for n in (u, w, h))
                if abs(along) >= length or abs(side) >= wide + r or abs(up) >= high + r:
                    continue
                hit = True
                flat = abs(u[2]) < 0.5
                down = up if h[2] >= 0 else -up
                low = high - BOX_WALL_MM - r + (down if flat else -abs(up))
                top = high - r - (down if flat else abs(up))
                if abs(side) + r <= wide - BOX_WALL_MM + JOIN_MM and min(low, top) >= -JOIN_MM:
                    clear = True
            if hit and not clear:
                return False
            inside = inside or clear
    return inside


def in_tube_boxes(
    bodies: list[Body], floors: dict[tuple[int, int], set[str]]
) -> dict[tuple[int, int], set[str]]:
    """Пары «труба - короб», где труба своя: названа в составе короба по номеру линии, а без
    списка - труб нужного диаметра в просвете на этаже ровно столько, сколько названо в пометке."""
    found: dict[tuple[int, int], set[str]] = {}
    for (i, k), where in floors.items():
        for one, two in ((i, k), (k, i)):
            if bodies[two].tubes and enclosed(bodies[one], bodies[two]):
                found[(one, two)] = where
    count: Counter[tuple[int, str]] = Counter()
    for (_, two), where in found.items():
        for floor in where:
            count[(two, floor)] += 1
    out: dict[tuple[int, int], set[str]] = {}
    for (one, two), where in found.items():
        pipe, box = bodies[one], bodies[two]
        limit, size = box.tubes or (0, 0.0)
        if box.holds:
            own = where if re.split("[~^]", pipe.name)[0] in box.holds else set()
        elif size and abs(2 * pipe.half_w - size) > JOIN_MM:
            own = set()
        else:
            own = {floor for floor in where if count[(two, floor)] == limit}
        out[(min(one, two), max(one, two))] = own
    return out


def check_clash(packages: list[Package], _: Json) -> list[Finding]:
    """Трубы, лотки и короба разных линий не проходят друг сквозь друга."""
    cells: dict[tuple[str, str, int, int], list[int]] = defaultdict(list)
    bodies: list[Body] = []
    for pack in packages:
        for view in pack.views:
            for line in view.lines:
                kind, pts = text(line, "kind"), points(line)
                if kind not in ("pipe", "tray", "riser", "box") or len(pts) < 2:
                    continue
                width, height = half_height(line)
                bodies.append(
                    Body(
                        pack.name,
                        text(line, "id"),
                        kind,
                        tuple(pts),
                        width,
                        height,
                        opening(line),
                        text(line, "product").startswith("fire_box.peregorodka"),
                        frozenset(text(c, "mark") for c in as_list(line.get("contents"))),
                        tubes_of(line),
                    )
                )
                own = {
                    cell
                    for a, b in pairwise(pts)
                    for cell in cells_of((a, b, width, height, ""), max(width, height))
                }
                for floor in floors_of(line, view):
                    for x, y in own:
                        cells[(view.key, floor, x, y)].append(len(bodies) - 1)
    floors: dict[tuple[int, int], set[str]] = defaultdict(set)
    for (_view, floor, _x, _y), near in cells.items():
        for i, k in combinations(sorted(set(near)), 2):
            floors[(i, k)].add(floor)
    bad: dict[tuple[str, str, str], list[tuple[int, str]]] = defaultdict(list)
    tubes = in_tube_boxes(bodies, floors)
    for (i, k), places in floors.items():
        where = places - tubes.get((i, k), set())
        if not where:
            continue
        one, two = bodies[i], bodies[k]
        if re.split("[~^]", one.name)[0] == re.split("[~^]", two.name)[0]:
            continue
        if boxed(one, two) or boxed(two, one):
            continue
        spot = (clash if "pipe" in (one.kind, two.kind) else clash_solid)(one, two)
        if spot:
            first, second = sorted((one.unit, two.unit))
            what = "трубы" if one.kind == two.kind == "pipe" else "лоток или короб"
            shown = f"{one.unit}/{one.name} и {two.unit}/{two.name}, этаж {min(where)}"
            place = f"{shown}, точка {spot[0]:.0f}/{spot[1]:.0f}/{spot[2]:.0f}"
            bad[(first, second, what)].append((len(where), place))
    return [
        Finding(
            "G10",
            building(first),
            f"{first} и {second}, {what}",
            max(found)[1],
            f"пар {len(found)}, по этажам {sum(n for n, _ in found)}",
            "разные уровни или обход",
            sum(n for n, _ in found),
        )
        for (first, second, what), found in sorted(bad.items())
    ]


@dataclass(frozen=True)
class Board:
    """Щит, шкаф или прибор: прямоугольник в плане под любым углом и высота."""

    unit: str
    mark: str
    at: Pt
    along: tuple[float, float]
    half: Pt  # вдоль фасада, в глубину, по высоте

    def local(self, p: Pt) -> Pt:
        x, y = p[0] - self.at[0], p[1] - self.at[1]
        ux, uy = self.along
        return x * ux + y * uy, y * ux - x * uy, p[2] - self.at[2]

    def reach(self, ax: float, ay: float) -> float:
        ux, uy = self.along
        return self.half[0] * abs(ux * ax + uy * ay) + self.half[1] * abs(ux * ay - uy * ax)

    def overlap(self, other: Board) -> float:
        """На сколько мм габариты вошли друг в друга; меньше нуля — просвет."""
        x, y = other.at[0] - self.at[0], other.at[1] - self.at[1]
        deep = self.half[2] + other.half[2] - abs(self.at[2] - other.at[2])
        for ux, uy in (self.along, other.along):
            for ax, ay in ((ux, uy), (-uy, ux)):
                deep = min(deep, self.reach(ax, ay) + other.reach(ax, ay) - abs(x * ax + y * ay))
        return deep


Boards = dict[tuple[str, str], list[Board]]


def board_boxes(packages: list[Package], kind: str = "equipment") -> Boards:
    """Щиты или приборы по видам и этажам."""
    least = (200, 250) if kind == "equipment" else (1, 1)
    boards: Boards = defaultdict(list)
    for pack in packages:
        for view in pack.views:
            for item in view.elements:
                wide, high = number(item, "w_mm") or 0, number(item, "h_mm") or 0
                spot = item.get("pos")
                if text(item, "type") != kind or wide < least[0] or high < least[1]:
                    continue
                if not isinstance(spot, list) or len(spot) != 3:
                    continue
                x, y, z = (float(cast(float, v)) for v in spot)
                axis = cast(list[float], item.get("axis") or [1, 0, 0])
                size = math.hypot(axis[0], axis[1])
                along = (axis[0] / size, axis[1] / size) if size else (1.0, 0.0)
                half = (wide / 2, (number(item, "length_mm") or 0) / 2, high / 2)
                board = Board(pack.name, text(item, "mark"), (x, y, z), along, half)
                for floor in floors_of(item, view):
                    boards[(view.key, floor)].append(board)
    return boards


def check_boards_apart(packages: list[Package], _: Json) -> list[Finding]:
    """Щиты и шкафы не стоят друг в друге."""
    bad: dict[tuple[str, str], list[tuple[int, str]]] = defaultdict(list)
    for (_view, floor), found in board_boxes(packages).items():
        for first, second in combinations(found, 2):
            deep = first.overlap(second)
            if deep > 10:
                one, two = sorted(f"{b.unit} {b.mark}" for b in (first, second))
                bad[(one, two)].append((round(deep), floor))
    return [
        Finding(
            "G12",
            one.split(" ")[0],
            f"{one} и {two}",
            f"этаж {max(found)[1]}",
            f"наложение до {max(found)[0]} мм, мест {len(found)}",
            "рядом, с проходом",
            len(found),
            max(found)[0],
        )
        for (one, two), found in sorted(bad.items())
    ]


def check_devices_apart(packages: list[Package], _: Json) -> list[Finding]:
    """Приборы не стоят друг в друге; прибор на своей монтажной коробке — не ошибка."""
    bad: dict[tuple[str, str], list[tuple[int, str]]] = defaultdict(list)
    for (_view, floor), found in board_boxes(packages, "terminal").items():
        cells: dict[tuple[int, int], list[int]] = defaultdict(list)
        for n, board in enumerate(found):
            (x0, y0, _z), dx, dy = board.at, board.reach(1, 0), board.reach(0, 1)
            for x in range(int((x0 - dx) // CELL_MM), int((x0 + dx) // CELL_MM) + 1):
                for y in range(int((y0 - dy) // CELL_MM), int((y0 + dy) // CELL_MM) + 1):
                    cells[(x, y)].append(n)
        for i, k in {pair for near in cells.values() for pair in combinations(near, 2)}:
            pair = (found[i], found[k])
            deep = pair[0].overlap(pair[1])
            boxes = sum(b.mark.startswith("Коробка") for b in pair)
            if deep <= DEVICE_MM or (pair[0].unit == pair[1].unit and boxes == 1):
                continue
            one, two = sorted(f"{b.unit} {b.mark}" for b in pair)
            middle = "/".join(f"{v:.0f}" for v in pair[0].at)
            bad[(one, two)].append((round(deep), f"этаж {floor}, точка {middle}"))
    return [
        Finding(
            "G13",
            one.split(" ")[0],
            f"{one} и {two}",
            max(places)[1],
            f"наложение до {max(places)[0]} мм, мест {len(places)}",
            "рядом",
            len(places),
            max(places)[0],
        )
        for (one, two), places in sorted(bad.items())
    ]


def check_through_board(packages: list[Package], _: Json) -> list[Finding]:
    """Линия, которая не кончается в щите или шкафу, не проходит сквозь него."""
    boards = board_boxes(packages)
    bad: dict[tuple[str, str], set[tuple[str, str]]] = defaultdict(set)
    for pack in packages:
        for view in pack.views:
            for line in view.lines:
                pts = points(line)
                if text(line, "kind") not in ("pipe", "tray", "riser", "box") or len(pts) < 2:
                    continue
                for floor in floors_of(line, view):
                    for board in boards.get((view.key, floor), ()):
                        path = [board.local(p) for p in pts]
                        if any(within(p, board.half, ENTRY_MM) for p in (path[0], path[-1])):
                            continue
                        if any(crosses(a, b, board.half) for a, b in pairwise(path)):
                            bad[(pack.name, board.mark)].add((base_id(line), floor))
    return [
        Finding(
            "G11",
            unit,
            f"сквозь {mark}",
            "{}, этаж {}".format(*min(found)),
            f"линий {len({name for name, _ in found})}, мест {len(found)}",
            "обход щита",
            len(found),
        )
        for (unit, mark), found in sorted(bad.items())
    ]


def within(p: Pt, half: Pt, spare: float) -> bool:
    return all(abs(p[i]) <= half[i] + spare for i in range(3))


def crosses(a: Pt, b: Pt, half: Pt) -> bool:
    """Отрезок в осях щита заходит в габарит глубже 5 мм."""
    start, stop = 0.0, 1.0
    for i in range(3):
        step, near, far = b[i] - a[i], 5 - half[i] - a[i], half[i] - 5 - a[i]
        if abs(step) < 1e-9:
            if near > 0 or far < 0:
                return False
            continue
        one, two = sorted((near / step, far / step))
        start, stop = max(start, one), min(stop, two)
    return start < stop


def check_same_place(packages: list[Package], _: Json) -> list[Finding]:
    """Разные трубы в одной точке: на модели одна, на деле ряд, которому нужно место."""
    out = []
    for pack in packages:
        bad: dict[str, list[tuple[int, str]]] = defaultdict(list)
        for view in pack.views:
            spots: dict[tuple[str, str, int, int], set[str]] = defaultdict(set)
            for line in view.lines:
                if text(line, "kind") != "pipe":
                    continue
                for a, b in pairwise(points(line)):
                    if math.dist(a[:2], b[:2]) < 1 and abs(a[2] - b[2]) > RUN_MM:
                        for floor in floors_of(line, view):
                            spot = (text(line, "layer"), floor, round(a[0] / 5), round(a[1] / 5))
                            spots[spot].add(base_id(line))
            for (layer, floor, x, y), lines in spots.items():
                if len(lines) > 1:
                    bad[layer].append((len(lines), f"этаж {floor}, точка {x * 5}/{y * 5}"))
        for layer, found in sorted(bad.items()):
            most, name = max(found)
            have = f"мест {len(found)}, труб в одном до {most}"
            out.append(Finding("G9", pack.name, layer, name, have, "в ряд", len(found), most))
    return out


def check_floors(packages: list[Package], _: Json) -> list[Finding]:
    out = []
    for pack in packages:
        bad = [
            text(item, "id")
            for view in pack.views
            for item in view.lines + view.elements
            if not set(names(item, "floors")) <= set(view.floors)
        ]
        if bad:
            out.append(
                Finding(
                    "G7",
                    pack.name,
                    "этажи",
                    ", ".join(bad[:3]),
                    f"объектов {len(bad)}",
                    "только этажи листа",
                    len(bad),
                )
            )
    return out


# ---------------------------------------------------------------- строки


def tube_size(name: str) -> float | None:
    if not name.startswith("Труба"):
        return None
    if re.search(r"Ø\d+\s?[–-]\s?\d", name):  # два размера в строке — дело R4
        return None
    found = re.search(r"Ø(\d+)", name) or re.search(r"\b(\d+) мм", name)
    return float(found.group(1)) if found else None


def check_tube_clips(packages: list[Package], config: Json) -> list[Finding]:
    """Держателей в пакете не меньше, чем просят все строки труб, а не только нарисованные трубы."""
    out = []
    for pack in packages:
        need, codes = 0.0, []
        for row in pack.rows:
            name = text(row, "name")
            ranged = re.match(r"Труба.*?Ø(\d+)", name)
            size = tube_size(name) or (float(ranged.group(1)) if ranged else None)
            if text(row, "unit") == "м" and size:
                step = next(v for k, v in CLIP_STEP_MM if size <= k)
                if any(fnmatch.fnmatch(pack.name, n) for n in names(config, "fire_packages")):
                    step = min(step, FIRE_STEP_MM)
                fire = any(fnmatch.fnmatch(pack.name, n) for n in names(config, "fire_packages"))
                if not fire and re.search("ж[её]стк|гладк", name) and "гофр" not in name:
                    step *= 2  # ОБ-6: гладкая труба — вдвое реже
                need += (number(row, "qty") or 0) / RESERVE * 1000 / step
                codes.append(text(row, "code"))
        have = sum(
            number(r, "qty") or 0 for r in pack.rows if text(r, "name").startswith("Держатель")
        )
        if have < need * 0.97:
            shown, lack = ", ".join(codes), round(need - have)
            out.append(
                Finding(
                    "N4", pack.name, "держатели", shown, f"{have:.0f} шт", f"от {need:.0f} шт", lack
                )
            )
    return out


def check_tube_sizes(packages: list[Package], _: Json) -> list[Finding]:
    out = []
    for pack in packages:
        named = {tube_size(text(r, "name")) for r in pack.rows if text(r, "unit") == "м"} - {None}
        drawn: dict[float, float] = defaultdict(float)
        for view in pack.views:
            for line in view.lines:
                size = number(line, "dn_mm")
                if text(line, "kind") == "pipe" and size:
                    drawn[size] += length_m(line) * len(floors_of(line, view))
        ranged = any(re.search(r"^Труба.*Ø\d+\s?[–-]", text(r, "name")) for r in pack.rows)
        for size, metres in sorted(drawn.items()):
            if size not in named and not ranged:
                rows = ", ".join(f"Ø{n:g}" for n in sorted(n for n in named if n)) or "труб нет"
                have, subject = f"в строках: {rows}", f"Ø{size:g}"
                out.append(
                    Finding(
                        "R5", pack.name, subject, f"{metres:.0f} м", have, subject, round(metres)
                    )
                )
    return out


def check_twice(packages: list[Package], _: Json) -> list[Finding]:
    seen: dict[tuple[str, str, float], list[str]] = defaultdict(list)
    codes: dict[tuple[str, str], list[str]] = defaultdict(list)
    everywhere: dict[str, list[str]] = defaultdict(list)
    for pack in packages:
        corp = building(pack.name)
        for row in pack.rows:
            code, qty = text(row, "code"), number(row, "qty") or 0
            if re.match(r"(DET|KREP|DERZH|KRYSHKA|KOROB)-", code):
                continue
            codes[(corp, code)].append(pack.name)
            everywhere[code].append(pack.name)
            if text(row, "unit") == "м" and qty != round(qty):  # круглые числа совпадают случайно
                seen[(corp, text(row, "name"), qty)].append(f"{pack.name} {code}")
    out = []
    for (corp, code), where in sorted(codes.items()):
        if len(where) > 1:
            out.append(
                Finding(
                    "R1", corp, code, ", ".join(where), "код в двух местах", "в одном", len(where)
                )
            )
    for code, where in sorted(everywhere.items()):
        corps = {building(w) for w in where}
        if "PA" in corps and len(corps) > 1:  # корпуса одинаковы по кодам, общие расчёты — нет
            shown = ", ".join(where)
            out.append(
                Finding(
                    "R1", "общие", code, shown, "в корпусе и в общем расчёте", "в одном", len(where)
                )
            )
    for (corp, name, qty), where in sorted(seen.items()):
        if len({w.split()[0] for w in where}) > 1 and qty > 1:
            out.append(
                Finding(
                    "R1",
                    corp,
                    name[:80],
                    "; ".join(where),
                    f"одинаковые строки по {qty:g}",
                    "одна",
                    len(where),
                )
            )
    return out


def check_rows(packages: list[Package], _: Json) -> list[Finding]:
    out = []
    for pack in packages:
        for row in pack.rows:
            lack = [k for k in ("code", "name", "unit") if not text(row, k)]
            qty = number(row, "qty")
            if qty is not None and (not math.isfinite(qty) or qty < 0):
                lack.append(f"qty {qty}")
            if qty is None and not text(row, "note"):
                lack.append("qty без причины")
            if text(row, "basis") not in UNITS_BASIS:
                lack.append(f"basis {text(row, 'basis')!r}")
            if lack:
                out.append(
                    Finding(
                        "R2",
                        pack.name,
                        text(row, "code") or text(row, "name")[:40],
                        "строка",
                        ", ".join(lack),
                        "заполнено",
                        len(lack),
                    )
                )
    return out


def check_asked(packages: list[Package], _: Json) -> list[Finding]:
    out = []
    for pack in packages:
        asked = {i for q in pack.questions for i in names(q, "ids")}
        silent = [
            text(r, "code")
            for r in pack.rows
            if text(r, "basis") == "assumption" and text(r, "code") not in asked
        ]
        if silent:
            out.append(
                Finding(
                    "R3",
                    pack.name,
                    "допущения",
                    ", ".join(silent[:6]),
                    f"без вопроса {len(silent)}",
                    "каждое в вопросе",
                    len(silent),
                )
            )
    return out


def check_sizes(packages: list[Package], _: Json) -> list[Finding]:
    out = []
    for pack in packages:
        for row in pack.rows:
            name = text(row, "name")
            if re.search(r"\d+[×х]\d+ и \d+[×х]\d+", name) or re.search(r"Ø\d+\s?[–-]\s?\d+", name):
                out.append(
                    Finding(
                        "R4",
                        pack.name,
                        text(row, "code"),
                        name[:80],
                        "несколько размеров",
                        "один",
                        1,
                    )
                )
    return out


def snapshot(packages: list[Package]) -> Json:
    """Слепок комплекта: строки и состав модели. С ним сверяют то, чего модель не подтверждает."""
    out: Json = {}
    for pack in packages:
        model: dict[str, float] = defaultdict(float)
        for view in pack.views:
            for line in view.lines:
                key = f"{text(line, 'layer')} {text(line, 'kind')}, м"
                model[key] += length_m(line) * len(floors_of(line, view))
            for item in view.elements:
                label = re.split(r"[\d(]", text(item, "mark"))[0].strip() or text(item, "subtype")
                model[f"{text(item, 'type')} {label}, шт"] += len(floors_of(item, view))
        rows = {text(r, "code"): number(r, "qty") for r in pack.rows}
        out[pack.name] = {"rows": rows, "model": {k: round(v, 1) for k, v in model.items()}}
    return out


def check_changed(packages: list[Package], config: Json) -> list[Finding]:
    """Что изменилось с последнего принятого комплекта: пропажа не пройдёт молча."""
    reference = config.get("reference_data")
    if not isinstance(reference, dict):
        return []
    now, out = snapshot(packages), []
    for name, value in now.items():
        old = cast(Json, reference.get(name) or {})
        for part, title in (("rows", "строка"), ("model", "модель")):
            was, new = (cast(Json, old.get(part) or {}), cast(Json, cast(Json, value)[part]))
            for key in sorted(set(was) | set(new)):
                before, after = number(was, key), number(new, key)
                if before == after and (key in was) == (key in new):
                    continue
                off = abs((after or 0) - (before or 0)) / max(abs(before or 0), 1.0) * 100
                if off > CHANGE_PCT or (key in was) != (key in new):
                    have = f"стало {after if key in new else 'нет'}"
                    want = f"было {before if key in was else 'нет'}"
                    out.append(
                        Finding("S1", name, f"{title} {key}", "эталон", have, want, round(off, 1))
                    )
    return out


Check = Callable[[list[Package], Json], list[Finding]]
RUN: dict[str, Check] = {
    "L1": check_lengths("L1"),
    "L2": check_lengths("L2"),
    "L3": check_lengths("L3"),
    "N1": check_clips,
    "N2": check_devices,
    "N3": check_apartments,
    "N4": check_tube_clips,
    "G1": check_joins,
    "G2": check_feeders,
    "G3": check_loops,
    "G4": check_fill,
    "G5": check_low,
    "G6": check_gap,
    "G7": check_floors,
    "G8": check_laying,
    "G9": check_same_place,
    "G10": check_clash,
    "G11": check_through_board,
    "G12": check_boards_apart,
    "G13": check_devices_apart,
    "R1": check_twice,
    "R2": check_rows,
    "R3": check_asked,
    "R4": check_sizes,
    "R5": check_tube_sizes,
    "S1": check_changed,
}


def registry() -> dict[str, Json]:
    listed = {
        text(c, "id"): c
        for c in cast(list[Json], json.loads((HERE / "checks.json").read_text(encoding="utf-8")))
    }
    if set(listed) != set(RUN):
        raise ControlError(f"checks.json и control.py расходятся: {sorted(set(listed) ^ set(RUN))}")
    return listed


def accepted_by(finding: Finding, config: Json) -> Json | None:
    for item in as_list(config.get("accepted")):
        limit = number(item, "limit")
        if not text(item, "reason") or limit is None:
            raise ControlError(f"принятое отклонение без причины или предела: {item}")
        same = item["check"] == finding.check and fnmatch.fnmatchcase(
            finding.package, text(item, "package")
        )
        if (
            same
            and fnmatch.fnmatchcase(finding.subject, text(item, "subject"))
            and finding.size <= limit
            and finding.worst <= (number(item, "limit_worst") or 0.0)
        ):
            return item
    return None


def own(finding: Finding, patterns: list[str]) -> bool:
    if any(fnmatch.fnmatch(finding.package, p) for p in patterns):
        return True
    if "_" in finding.package:
        return False
    parts = re.findall(r"\b(?:K\d|PA)_[A-Z]\b", f"{finding.subject} {finding.where} {finding.have}")
    return not parts or any(fnmatch.fnmatch(p, q) for p in parts for q in patterns)


def expected(finding: Finding, config: Json) -> Json | None:
    """Изменение эталона, названное в задании: пакет, предмет и причина."""
    if finding.check != "S1":
        return None
    for item in as_list(config.get("expected")):
        if not text(item, "reason"):
            raise ControlError(f"ожидаемое изменение без причины: {item}")
        same = fnmatch.fnmatchcase(finding.package, text(item, "package"))
        if same and fnmatch.fnmatchcase(finding.subject, text(item, "subject")):
            return {**item, "status": "названо в задании"}
    return None


@dataclass
class Result:
    fresh: list[Finding]
    known: list[tuple[Finding, Json]]
    checks: list[str]
    idle: list[str]  # проверки, для которых в object.json нет ни одного правила
    open_rows: dict[str, list[str]]  # единица -> строки, которые модель не подтверждает
    total: Counter[str]


def coverage(packages: list[Package], config: Json) -> tuple[dict[str, list[str]], Counter[str]]:
    """Какие строки никто не сверяет с моделью: молчание контролёра о них ничего не значит."""
    open_rows: dict[str, list[str]] = defaultdict(list)
    total: Counter[str] = Counter()
    rules = [r for check in ("L1", "L2", "L3") for r in row_rules(config, check)]
    for pack in packages:
        used = [text(e, "product") for v in pack.views for e in v.elements]
        clips = {text(q, "clip") for v in pack.views for q in v.lines} - {""}
        mine = [r for r in rules if fnmatch.fnmatch(pack.name, text(r, "packages"))]
        for row in pack.rows:
            code, unit = text(row, "code"), text(row, "unit")
            total[unit] += 1
            if unit == "м":
                seen = any(
                    re.search(text(r, "row"), code)
                    and re.search(text(r, "row_name"), text(row, "name"))
                    for r in mine
                )
            elif "ержатель" in text(row, "name"):
                seen = bool(clips)
            else:
                seen = any(u.startswith(f"dev.{code.lower()}") for u in used)
            if not seen:
                open_rows[unit].append(f"{pack.name} {code}")
    return open_rows, total


def control(folder: Path, config: Json, section: str | None, only: str | None) -> Result:
    listed = registry()
    packages = [read_package(p) for p in sorted(folder.glob("*.zip"))]
    if not packages:
        raise ControlError(f"в {folder} нет пакетов")
    patterns: list[str] = []
    if section:
        source = (HERE / "sections.json").read_text(encoding="utf-8")
        sections = cast(list[Json], json.loads(source))
        chosen = next((s for s in sections if s["id"] == section), None)
        if chosen is None:
            raise ControlError(f"раздела {section} нет в sections.json")
        # пакеты вне корпусов (стоянка) у каждого объекта называются по-своему
        special = cast(Json, config.get("section_packages") or {})
        patterns = names(special, section) or names(chosen, "packages")
        if not patterns:
            raise ControlError(f"у раздела {section} нет своих пакетов: проверяет человек")
    wanted = [
        n
        for n in names(config, "packages_expected")
        if not patterns or any(fnmatch.fnmatch(n, p) for p in patterns)
    ]
    lack = sorted(set(wanted) - {p.name for p in packages})
    if lack:
        raise ControlError(f"комплект не полон, нет: {', '.join(lack)}")
    if only and only not in listed:
        raise ControlError(f"проверки {only} нет в checks.json")
    checks = [
        k
        for k, c in listed.items()
        if (not section or section in names(c, "sections")) and (not only or k == only)
    ]
    mine = [
        p for p in packages if not patterns or any(fnmatch.fnmatch(p.name, q) for q in patterns)
    ]
    idle = [
        c
        for c in checks
        if c in ("L1", "L2", "L3")
        and not any(
            fnmatch.fnmatch(p.name, text(r, "packages")) for r in row_rules(config, c) for p in mine
        )
    ]
    if "S1" in checks and not isinstance(config.get("reference_data"), dict):
        idle.append("S1")
    fresh: list[Finding] = []
    known: list[tuple[Finding, Json]] = []
    for name in checks:
        for finding in RUN[name](packages, config):
            if patterns and not own(finding, patterns):
                continue
            item = expected(finding, config) or accepted_by(finding, config)
            if item is None:
                fresh.append(finding)
            else:
                known.append((finding, item))
    return Result(fresh, known, checks, idle, *coverage(mine, config))


def load_config(path: Path, task: Path | None = None) -> Json:
    config = load_json(path)
    name = text(config, "reference")
    if name:
        config["reference_data"] = load_json(path.parent / name)
    fixed = cast(Json, config.get("fixed") or {})
    own_rules = [
        rule
        for file in sorted(path.parent.glob("stroki-*.json"))
        for rule in as_list(load_json(file).get("lengths"))
        if not text(rule, "since") or text(rule, "packages") in names(fixed, text(rule, "since"))
    ]  # соответствие строк слоям пишет раздел, смотрит оркестратор; правило с «since» ждёт,
    # пока пакет не назван в fixed: новый код строки появится только после правки пакета
    config["lengths"] = as_list(config.get("lengths")) + own_rules
    if task:
        config["expected"] = load_json(task).get("expected") or []
    return config


def show(result: Result, everything: bool, uncovered: bool) -> None:
    listed = registry()
    for finding in result.fresh:
        rule = listed[finding.check]
        print(
            f"[{finding.check}] {finding.package} · {finding.subject} · {finding.where}\n"
            f"    есть: {finding.have}; должно быть: {finding.want}\n"
            f"    правила {', '.join(names(rule, 'rules'))}; искать: {text(rule, 'fix')}"
        )
    if everything:
        for finding, item in result.known:
            print(
                f"(известно, {text(item, 'status')}) [{finding.check}] {finding.package} · "
                f"{finding.subject}: {finding.have} — {text(item, 'reason')}"
            )
    if uncovered:
        for unit, rows in sorted(result.open_rows.items()):
            print(f"Не сверено с моделью, {unit}: {', '.join(rows)}")
    if result.idle:
        print(f"НЕ НАСТРОЕНО, ничего не проверяет: {', '.join(result.idle)}")
    parts = [
        f"{unit} — {total - len(result.open_rows.get(unit, []))} из {total}"
        for unit in ("м", "шт", "компл")
        if (total := result.total[unit])
    ]
    print(f"Строк сверено с моделью: {'; '.join(parts)}. Остальные держит только эталон (S1).")
    states = Counter(text(item, "status") for _, item in result.known)
    known = ", ".join(f"{k} {v}" for k, v in sorted(states.items())) or "нет"
    print(f"Проверок {len(result.checks)}, новых нарушений {len(result.fresh)}. Известные: {known}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Контролёр построенных ЭОМ и СС")
    parser.add_argument("--config", type=Path, default=ROOT / "private/eom-p/kontrol/object.json")
    parser.add_argument("--packages", type=Path, default=None)
    parser.add_argument("--section", default=None)
    parser.add_argument("--check", default=None)
    parser.add_argument("--task", type=Path, default=None, help="задание с ожидаемыми изменениями")
    parser.add_argument("--report", type=Path, default=None)
    parser.add_argument("--all", action="store_true", help="показать и известные отклонения")
    parser.add_argument("--uncovered", action="store_true", help="строки, не сверенные с моделью")
    parser.add_argument("--save-reference", type=Path, default=None, help="записать эталон S1")
    args = parser.parse_args(argv)
    try:
        config = load_config(args.config, args.task)
        folder = args.packages or (args.config.parent / text(config, "packages")).resolve()
        result = control(folder, config, args.section, args.check)
        if args.save_reference:
            packages = [read_package(p) for p in sorted(folder.glob("*.zip"))]
            data = json.dumps(snapshot(packages), ensure_ascii=False, sort_keys=True)
            args.save_reference.write_text(data, encoding="utf-8")
        show(result, args.all, args.uncovered)
        if args.report:
            report = {
                "packages": str(folder),
                "section": args.section,
                "checks": result.checks,
                "idle": result.idle,
                "new": [asdict(f) for f in result.fresh],
                "known": [
                    {**asdict(f), "status": i["status"], "reason": i["reason"]}
                    for f, i in result.known
                ],
            }
            args.report.write_text(
                json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8"
            )
    except ControlError as error:
        print(f"КОНТРОЛЬ НЕ ВЫПОЛНЕН: {error}")
        return 2
    except (LookupError, TypeError, ValueError, AttributeError, OSError) as error:
        print(f"КОНТРОЛЬ НЕ ВЫПОЛНЕН: пакет или настройка не того вида: {error!r}")
        return 2
    return 1 if result.fresh else 0


if __name__ == "__main__":
    sys.exit(main())
