"""Контролёр и шлюз на придуманных пакетах: молчат на верном, находят испорченное."""

from __future__ import annotations

import copy
import json
import math
import sys
import zipfile
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import control
import stop_gate

Json = dict[str, object]


def line(ident: str, layer: str, kind: str, pts: list[list[float]], **more: object) -> Json:
    return {"id": ident, "layer": layer, "kind": kind, "pts": pts, **more}


def row(code: str, name: str, unit: str, qty: float, basis: str = "geometry") -> Json:
    return {"code": code, "name": name, "unit": unit, "qty": qty, "basis": basis}


def good() -> dict[str, dict[str, list[Json]]]:
    """Корпус К9, этажи 2 и 3: щит, труба 10 м, кабель в лотке 20 м, отпайка."""
    cable = line("L-1~1", "T-EOM-FEED", "cable", [[0, 0, 2500], [20000, 0, 2500]], dn_mm=15)
    pipe = line("L-1~a", "T-EOM-FEED", "pipe", [[20000, 0, 2500], [30000, 0, 2500]], dn_mm=32)
    pipe |= {"clip": "clip.32.p", "clip_step_mm": 500}
    tray = line("T-1", "T-EOM-TRAY", "tray", [[0, 0, 2500], [20000, 0, 2500]], w_mm=100, h_mm=50)
    tray |= {"contents": [{"product": "cable.x", "count": 1}], "fill_pct": 10}
    panel: Json = {"id": "P-1", "type": "equipment", "mark": "ЩЭ-1", "pos": [0, 0, 1500]}
    panel |= {
        "axis": [1000, 0, 0],
        "w_mm": 800,
        "length_mm": 200,
        "h_mm": 1400,
        "product": "dev.panelx",
    }
    apartment: Json = {"id": "A-1", "type": "equipment", "mark": "ЩМк", "pos": [30000, 0, 1700]}
    apartment["product"] = "dev.flat"
    rows = [
        row("PIPE", "Труба Ø32", "м", 21.4),
        row("TRAY", "Лоток 100×50 мм", "м", 40),
        row("CABLE", "Кабель 5×6", "м", 70.2),
        row("PANEL", "Щит этажный", "шт", 2),
        row("FLAT", "Щит механизации", "шт", 2),
        row("DERZH-32-P", "Держатель", "шт", 40),
        row("GUESS", "Принятое", "шт", 1, "assumption"),
    ]
    feeder = line("CAB-1", "T-EOM-CAB", "leadin", [[0, 500, 1500], [0, 90, 1500]])
    return {
        "K9_A": {"rows": [], "questions": [], "lines": [feeder], "elements": []},
        "K9_D": {
            "rows": rows,
            "questions": [{"text": "?", "ids": ["GUESS"]}],
            "lines": [cable, pipe, tray],
            "elements": [panel, apartment],
        },
        "K9_H": {
            "rows": [
                row("OUT", "Вывод", "шт", 2),
                row("TUBE", "Труба Ø16", "м", 42.8),
                row("DERZH-16-P", "Держатель", "шт", 80),
            ],
            "questions": [],
            "lines": [
                line(
                    "U-1",
                    "T-SS-NET",
                    "pipe",
                    [[0, 400, 2800], [20000, 400, 2800]],
                    dn_mm=16,
                    clip="clip.16.p",
                    clip_step_mm=500,
                )
            ],
            "elements": [
                {
                    "id": "O-1",
                    "type": "terminal",
                    "mark": "Вывод",
                    "product": "dev.out",
                    "pos": [0, 0, 0],
                }
            ],
        },
    }


CONFIG: Json = {
    "packages": "packs",
    "packages_expected": ["K9_A", "K9_D", "K9_H"],
    "lengths": [
        {
            "check": "L1",
            "name": "труба",
            "packages": "K?_D",
            "row": "^PIPE",
            "layers": ["T-EOM-FEED"],
            "kinds": ["pipe"],
        },
        {
            "check": "L2",
            "name": "кабель",
            "packages": "K?_D",
            "row": "^CABLE$",
            "layers": ["T-EOM-FEED"],
            "kinds": ["cable", "pipe"],
            "per_line_m": 3,
        },
        {
            "check": "L3",
            "name": "лоток",
            "packages": "K?_D",
            "row": "^TRAY",
            "layers": ["T-EOM-TRAY"],
            "kinds": ["tray"],
            "factor": 1,
        },
    ],
    "apartments": [
        {"packages": "K?_D", "name": "щиты", "mark": "^ЩМк"},
        {"packages": "K?_H", "name": "выводы", "mark": "^Вывод"},
    ],
    "feeders": {"feeder_packages": "K?_A", "panel_packages": "K?_D", "panel_mark": "^ЩЭ"},
    "loop_layers": ["T-EOM-FEED"],
    "accepted": [],
}


def write(folder: Path, packs: dict[str, dict[str, list[Json]]], config: Json) -> Path:
    (folder / "packs").mkdir(parents=True, exist_ok=True)
    for name, pack in packs.items():
        view = {
            "view_key": "v",
            "floors": ["2", "3"],
            "products": [{"key": "cable.x", "od_mm": 25.2}],
            "polylines": pack["lines"],
            "elements": pack["elements"],
        }
        with zipfile.ZipFile(folder / "packs" / f"{name}.zip", "w") as archive:
            archive.writestr("quantities.json", json.dumps({"rows": pack["rows"]}))
            archive.writestr("questions.json", json.dumps({"rows": pack["questions"]}))
            archive.writestr("views/v00.json", json.dumps(view))
    path = folder / "object.json"
    path.write_text(json.dumps(config), encoding="utf-8")
    return path


def found(folder: Path, packs: dict[str, dict[str, list[Json]]], config: Json = CONFIG) -> set[str]:
    write(folder / "etalon", good(), config)
    sample = [control.read_package(p) for p in sorted((folder / "etalon/packs").glob("*.zip"))]
    write(folder, packs, config)
    full = {**config, "reference_data": control.snapshot(sample)}
    result = control.control(folder / "packs", full, None, None)
    return {f.check for f in result.fresh}


def test_good_is_silent(tmp_path: Path) -> None:
    assert found(tmp_path, good()) == set()


def spoil(name: str) -> dict[str, dict[str, list[Json]]]:
    packs = copy.deepcopy(good())
    d, h = packs["K9_D"], packs["K9_H"]
    rows = {str(r["code"]): r for r in d["rows"]}
    if name == "L1":
        rows["PIPE"]["qty"] = 10.7
    elif name == "L2":
        rows["CABLE"]["qty"] = 64.2
    elif name == "L3":
        rows["TRAY"]["qty"] = 20
    elif name == "N1":
        rows["DERZH-32-P"]["qty"] = 20
    elif name == "N2":
        rows["PANEL"]["qty"] = 3
    elif name == "N3":
        h["elements"][0]["floors"] = ["2"]
    elif name == "G1":
        d["lines"][1]["pts"] = [[20000, 0, 2560], [30000, 0, 2560]]
    elif name == "G2":
        packs["K9_A"]["lines"].append(copy.deepcopy(packs["K9_A"]["lines"][0]))
    elif name == "G3":
        d["lines"][1]["pts"] = [
            [20000, 0, 2500],
            [24750, 0, 2500],
            [24750, 500, 2500],
            [20000, 500, 2500],
        ]
    elif name == "G4":
        d["lines"][2]["fill_pct"] = 0
    elif name == "G5":
        d["lines"][2]["pts"] = [[0, 0, 2010], [20000, 0, 2010]]
    elif name == "G6":
        h["lines"][0]["pts"] = [[0, 100, 2500], [20000, 100, 2500]]
    elif name == "G8":
        d["lines"][0] |= {
            "laid_in": "лоток",
            "pts": [[0, 0, 2500], [20000, 0, 2500], [20000, 0, 500]],
        }
    elif name == "G9":
        drop: list[list[float]] = [[5000, 3000, 2500], [5000, 3000, 500]]
        d["lines"] += [line(f"V-{n}", "T-EOM-LIGHT", "pipe", drop, dn_mm=32) for n in (1, 2)]
    elif name == "G10":
        ends: list[list[float]] = [[5000, -900, 2500], [5000, 900, 2500]]
        d["lines"].append(line("X-1", "T-EOM-LIGHT", "pipe", ends, dn_mm=20))
    elif name == "G11":
        board = {"pos": [10000, 0, 2500], "w_mm": 800, "h_mm": 900, "length_mm": 200}
        packs["K9_A"]["elements"].append(
            {"id": "B", "type": "equipment", "mark": "ЩЭ9", "axis": [1, 0, 0]} | board
        )
    elif name == "G12":
        for mark, x in (("ЩЭ9", 50000), ("ШПС9", 50300)):
            packs["K9_A"]["elements"].append(
                {"id": mark, "type": "equipment", "mark": mark, "axis": [1, 0, 0]}
                | {"pos": [x, 9000, 1500], "w_mm": 800, "h_mm": 900, "length_mm": 200}
            )
    elif name == "G13":
        for mark, x in (("Датчик", 50000), ("Модуль", 50030)):
            packs["K9_A"]["elements"].append(
                {"id": mark, "type": "terminal", "mark": mark, "axis": [1, 0, 0]}
                | {"pos": [x, 9000, 1500], "w_mm": 80, "h_mm": 80, "length_mm": 80}
            )
    elif name == "N4":
        d["rows"].append(row("MORE", "Труба Ø20 мм", "м", 100))
    elif name == "R5":
        rows["PIPE"]["name"] = "Труба Ø25"
    elif name == "G7":
        d["elements"][0]["floors"] = ["2", "9"]
    elif name == "S1":
        rows["GUESS"]["qty"] = 10
    elif name == "R1":
        h["rows"].append(row("PIPE", "Труба", "м", 1))
    elif name == "R2":
        rows["TRAY"]["basis"] = "как-нибудь"
    elif name == "R3":
        d["questions"] = []
    elif name == "R4":
        rows["TRAY"]["name"] = "Лоток 100×50 и 200×50 мм"
    return packs


@pytest.mark.parametrize("name", sorted(control.RUN))
def test_each_check_finds_its_error(tmp_path: Path, name: str) -> None:
    assert name in found(tmp_path, spoil(name))


def test_lost_things_are_not_success(tmp_path: Path) -> None:
    """Находки ревью: пропажа отпаек, приборов, системы целиком и выросшая величина не проходят."""
    packs = good()
    packs["K9_A"]["lines"] = []
    assert "G2" in found(tmp_path / "a", packs)
    packs = good()
    packs["K9_D"]["elements"] = []
    assert "S1" in found(tmp_path / "b", packs)
    packs = good()
    d = packs["K9_D"]
    d["lines"] = [q for q in d["lines"] if q["kind"] != "tray"]
    d["rows"] = [r for r in d["rows"] if r["code"] != "TRAY"]
    assert "L3" in found(tmp_path / "c", packs)
    packs = good()
    packs["K9_D"]["elements"][0]["product"] = "dev.nobody"
    assert "N2" in found(tmp_path / "d", packs)


def test_worst_place_is_limited_too(tmp_path: Path) -> None:
    item: Json = {"check": "G5", "package": "K9_D", "subject": "*", "limit": 9, "status": "ждёт"}
    item |= {"reason": "г", "limit_worst": 20}
    packs = spoil("G5")
    assert "G5" not in found(tmp_path / "a", packs, {**CONFIG, "accepted": [item]})
    packs["K9_D"]["lines"][2]["pts"] = [[0, 0, 1500], [20000, 0, 1500]]
    assert "G5" in found(tmp_path / "b", packs, {**CONFIG, "accepted": [item]})


def test_gap_at_any_angle(tmp_path: Path) -> None:
    packs = good()
    packs["K9_D"]["lines"][2]["pts"] = [[0, 0, 2500], [10000, 10000, 2500]]
    packs["K9_H"]["lines"][0]["pts"] = [[0, 150, 2500], [10000, 10150, 2500]]
    assert "G6" in found(tmp_path, packs)


def test_fill_is_counted_by_cables(tmp_path: Path) -> None:
    packs = good()
    packs["K9_D"]["lines"][2]["contents"] = [{"product": "cable.x", "count": 9}]
    assert "G4" in found(tmp_path, packs)


def test_named_change_is_not_a_finding(tmp_path: Path) -> None:
    named: Json = {"package": "K9_D", "subject": "строка GUESS", "reason": "задание"}
    assert found(tmp_path, spoil("S1"), {**CONFIG, "expected": [named]}) == set()


def test_pipe_inside_tray_is_found(tmp_path: Path) -> None:
    packs = good()
    packs["K9_D"]["lines"][1]["pts"] = [[15000, 0, 2500], [25000, 0, 2500]]
    assert "G8" in found(tmp_path, packs)


def test_pipe_beside_turned_riser_is_outside() -> None:
    """Стояк 300×100 открыт по −y: труба в 60 мм перед ним снаружи, в 40 мм — внутри."""
    tray: control.Tray = ((0, 0, 0), (0, 0, 3000), 150, 50)
    grid = control.tray_grid([tray])
    front: list[control.Pt] = [(0, -60, 0), (0, -60, 3000)]
    inner: list[control.Pt] = [(120, -40, 0), (120, -40, 3000)]
    turned = {tray: (0.0, -1.0, 0.0)}
    assert control.outside_m(front, grid, 0.0)[1] > 2.9
    assert control.outside_m(front, grid, 0.0, turned)[1] == 0
    assert control.outside_m(inner, grid, 0.0, turned)[1] > 2.9


def test_clash_knows_bypass_and_entry() -> None:
    """Обход уровнем и ввод трубы в лоток — не столкновение, труба сквозь лоток — столкновение."""
    pipe = control.Body("K9_D", "a", "pipe", ((0, 0, 2500), (2000, 0, 2500)), 10, 10)
    over = control.Body("K9_D", "b", "pipe", ((1000, -900, 2521), (1000, 900, 2521)), 10, 10)
    through = control.Body("K9_D", "c", "pipe", ((1000, -900, 2510), (1000, 900, 2510)), 10, 10)
    tray = control.Body("K9_D", "t", "tray", ((1000, -900, 2500), (1000, 900, 2500)), 50, 50)
    entry = control.Body("K9_D", "e", "pipe", ((0, 0, 2500), (1000, 0, 2500)), 10, 10)
    high = control.Body("K9_D", "h", "tray", ((1000, -900, 2561), (1000, 900, 2561)), 50, 50)
    assert control.clash(pipe, over) is None and control.clash(pipe, through)
    assert control.clash(pipe, tray) and control.clash(tray, pipe)
    assert control.clash(entry, tray) is None and control.clash(pipe, high) is None
    beside = control.Body("K9_D", "s", "pipe", ((0, 5, 2500), (2000, 5, 2500)), 10, 10)
    from_box = control.Body("K9_D", "d", "pipe", ((0, 5, 2500), (0, 900, 2500)), 10, 10)
    assert control.clash(pipe, beside) and control.clash(pipe, from_box) is None


def test_turned_boards_are_measured_by_their_own_sides() -> None:
    """Ряд панелей под 20°: рамки по осям площадки накладываются, сами панели — нет."""
    turn = (math.cos(math.radians(20)), math.sin(math.radians(20)))
    one = control.Board("K9_A", "a", (0, 0, 1000), turn, (1500, 300, 1000))
    apart = control.Board("K9_A", "b", (-turn[1] * 700, turn[0] * 700, 1000), turn, one.half)
    close = control.Board("K9_A", "c", (-turn[1] * 500, turn[0] * 500, 1000), turn, one.half)
    assert round(one.overlap(apart)) == -100 and round(one.overlap(close)) == 100


def test_unset_check_is_reported(tmp_path: Path) -> None:
    config = write(tmp_path, good(), {**CONFIG, "lengths": control.as_list(CONFIG["lengths"])[:1]})
    result = control.control(tmp_path / "packs", control.load_config(config), "03", None)
    assert {"L2", "L3"} <= set(result.idle)
    assert "K9_D CABLE" in result.open_rows["м"]


def test_every_finding_belongs_to_a_section() -> None:
    sections = json.loads((control.HERE / "sections.json").read_text(encoding="utf-8"))
    builders = {s["id"] for s in sections if s["packages"]}
    for name, item in control.registry().items():
        if name not in ("G2", "N3"):
            assert set(control.names(item, "sections")) == builders, name


def test_missing_row_is_found(tmp_path: Path) -> None:
    packs = good()
    packs["K9_D"]["rows"] = [r for r in packs["K9_D"]["rows"] if r["code"] != "PIPE"]
    assert "L1" in found(tmp_path, packs)


ANY: Json = {"package": "*", "subject": "*", "reason": "тест не об этом"}


def test_accepted_has_limit_and_reason(tmp_path: Path) -> None:
    item: Json = {
        "check": "L1",
        "package": "K9_D",
        "subject": "труба",
        "limit": 100.0,
        "status": "ждёт",
        "reason": "г",
    }
    assert found(tmp_path, spoil("L1"), {**CONFIG, "expected": [ANY], "accepted": [item]}) == set()
    assert found(
        tmp_path, spoil("L1"), {**CONFIG, "expected": [ANY], "accepted": [{**item, "limit": 49.0}]}
    ) == {"L1"}
    with pytest.raises(control.ControlError):
        found(tmp_path, spoil("L1"), {**CONFIG, "accepted": [{**item, "reason": ""}]})


def test_incomplete_set_is_not_success(tmp_path: Path) -> None:
    packs = good()
    del packs["K9_H"]
    config = write(tmp_path, packs, CONFIG)
    assert control.main(["--config", str(config)]) == 2
    assert control.main(["--config", str(config), "--section", "03"]) != 2


def test_broken_package_is_a_refusal(tmp_path: Path) -> None:
    packs = good()
    del packs["K9_D"]["lines"][0]["pts"]
    assert control.main(["--config", str(write(tmp_path, packs, CONFIG))]) == 2


def test_section_sees_only_its_packages(tmp_path: Path) -> None:
    config = write(tmp_path, spoil("L1"), CONFIG)
    assert control.main(["--config", str(config), "--section", "03"]) == 1
    assert control.main(["--config", str(config), "--section", "07"]) == 0


def test_object_gives_section_its_own_packages(tmp_path: Path) -> None:
    extra = {**CONFIG, "section_packages": {"07": ["K?_F", "K9_D"]}}
    config = write(tmp_path, spoil("L1"), extra)
    assert control.main(["--config", str(config), "--section", "07"]) == 1
    assert control.main(["--config", str(config), "--section", "02"]) == 0


def test_gate_returns_twice_then_lets_go(tmp_path: Path) -> None:
    folder = tmp_path / "private" / "дом" / "kontrol"
    write(folder, spoil("L1"), CONFIG)
    task = folder / "zadanie-03.json"
    task.write_text(json.dumps({"packages": "packs"}), encoding="utf-8")
    argv = ["--section", "03", "--root", str(tmp_path)]
    assert [stop_gate.main(argv) for _ in range(3)] == [2, 2, 0]
    assert json.loads(task.read_text(encoding="utf-8"))["state"] == "не сошлось"
    assert stop_gate.main(argv) == 2  # новый запуск снова под контролем
    write(folder, good(), CONFIG)
    assert stop_gate.main(argv) == 0
    assert json.loads(task.read_text(encoding="utf-8"))["state"] == "сошлось"


def test_broken_task_does_not_hold_agent(tmp_path: Path) -> None:
    folder = tmp_path / "private" / "дом" / "kontrol"
    folder.mkdir(parents=True)
    (folder / "zadanie-03.json").write_text("{", encoding="utf-8")
    assert stop_gate.main(["--section", "03", "--root", str(tmp_path)]) == 0
    assert (folder / "zadanie-03.oshibka.txt").exists()


def test_gate_without_task_is_silent(tmp_path: Path) -> None:
    assert stop_gate.main(["--section", "03", "--root", str(tmp_path)]) == 0


def body(name: str, kind: str, pts: list[control.Pt], half: tuple[float, float]) -> control.Body:
    return control.Body("K9_A", name, kind, tuple(pts), *half)


def test_foreign_box_is_not_a_sleeve() -> None:
    tray = body("л.1", "tray", [(0, 0, 3000), (5000, 0, 3000)], (100, 25))
    own = body("кор.1", "box", [(500, 0, 3020), (4500, 0, 3020)], (220, 163))
    cross = body("кор.2", "box", [(2000, -3000, 3100), (2000, 3000, 3100)], (170, 163))
    above = body("кор.3", "box", [(2000, -3000, 3300), (2000, 3000, 3300)], (170, 163))
    guest = control.Body("K9_B", "л.9", "tray", tray.pts, 100, 25)
    assert control.boxed(tray, own) and not control.boxed(tray, cross)
    assert not control.boxed(guest, own) and control.clash_solid(guest, own)
    assert control.clash_solid(tray, cross) and control.clash_solid(own, cross)
    assert control.clash_solid(tray, above) is None


def test_drop_goes_through_box_beside_its_axis() -> None:
    drop = body("л.1", "tray", [(9000, 70, 3085), (0, 70, 3085), (0, 70, 2187)], (50, 25))
    box = body("кор.2", "box", [(4000, 0, 2755), (-3000, 0, 2755)], (220, 163))
    spot = control.clash_solid(drop, box)
    assert spot and abs(spot[0]) < 60 and 2590 - 50 < spot[2] < 2920 + 50


def test_tray_joined_by_its_end_is_not_a_clash() -> None:
    main = body("л.1", "tray", [(0, 0, 3000), (5000, 0, 3000)], (100, 50))
    branch = body("л.2", "tray", [(2000, 0, 3000), (2000, 3000, 3000)], (50, 50))
    through = body("л.3", "tray", [(2000, -2000, 3000), (2000, 3000, 3000)], (50, 50))
    assert control.clash_solid(main, branch) is None and control.clash_solid(main, through)


def test_riser_is_turned_by_its_open_side() -> None:
    """Стояк 400х100 у стены: сосед перед бортом свободен, сбоку от оси - занят."""
    pts = ((0, 0, 0), (0, 0, 3000))
    riser = control.Body("K9_A", "ст.1", "riser", pts, 200, 50, (0.0, 1.0, 0.0))
    front = control.Body("K9_B", "ст.2", "riser", ((0, 120, 0), (0, 120, 3000)), 50, 50, riser.up)
    side = control.Body("K9_B", "ст.3", "riser", ((180, 0, 0), (180, 0, 3000)), 50, 50, riser.up)
    assert control.clash_solid(riser, front) is None and control.clash_solid(riser, side)
    near = control.Body("K9_B", "т.1", "pipe", ((-900, 120, 1500), (900, 120, 1500)), 10, 10)
    into = control.Body("K9_B", "т.2", "pipe", ((-900, 0, 1500), (900, 0, 1500)), 10, 10)
    assert control.clash(near, riser) is None and control.clash(into, riser)


def test_steep_tray_moves_aside_with_height() -> None:
    """Подъём 1000 мм с уходом вбок на 400: вверху лоток уже не над своей нижней точкой."""
    steep = ((0.0, 0.0, 2000.0), (400.0, 0.0, 3000.0), 50.0, 50.0)
    assert control.inside_tray((400, 0, 2990), steep, 0.0)
    assert not control.inside_tray((0, 0, 2990), steep, 0.0)


def stand(parts: list[list[float]], sleeves: list[Json], **more: object) -> control.Package:
    """Стояк из кусков [низ, верх] в точке 0, 0 и гильзы рядом."""
    lines = [
        line(f"СТ~{i}", "T-EOM-TRAY", "riser", [[0, 0, a], [0, 0, b]], w_mm=300, h_mm=100, **more)
        for i, (a, b) in enumerate(parts)
    ]
    return control.Package("K9_B", [], [], [control.View("v", ["2"], lines, sleeves, {})])


def sleeve(z: float, size: float = 300, x: float = 40) -> Json:
    mark = "GILZA-PL-65-B"
    base: Json = {"id": f"г{z}", "type": "sleeve", "mark": mark, "pos": [x, 0, z]}
    return base | {"axis": [0, 0, 1000], "w_mm": 75.5, "length_mm": size}


def test_tray_is_cut_only_at_a_plate() -> None:
    cut = [[0.0, 2700.0], [3300.0, 5000.0]]
    assert control.check_joins([stand(cut, [sleeve(3000)])], {}) == []
    assert control.check_joins([stand(cut, [])], {})  # гильз нет
    assert control.check_joins([stand(cut, [sleeve(3000, x=900)])], {})  # гильзы чужие
    assert control.check_joins([stand(cut, [sleeve(1000)])], {})  # гильза не в разрыве
    assert control.check_joins([stand([[0, 1000], [3300, 5000]], [sleeve(3000)])], {})  # 2,3 м


def test_assembled_tray_is_cut_at_a_plate_too() -> None:
    low = line("л~1", "T-EOM-TRAY", "tray", [[-3000, 0, 1000], [0, 0, 1000], [0, 0, 2700]])
    high = line("л~2", "T-EOM-TRAY", "tray", [[0, 0, 3300], [0, 0, 4000], [3000, 0, 4000]])
    pack = control.Package("K9_B", [], [], [control.View("v", ["2"], [low, high], [], {})])
    assert control.check_joins([pack], {})
    pack.views[0].elements.append(sleeve(3000))
    assert control.check_joins([pack], {}) == []
    high["pts"] = [[600, 0, 3300], [3000, 0, 3300]]  # выше плиты лоток идёт не отсюда
    assert control.check_joins([pack], {})


def laying(elements: list[Json], pts: list[list[float]]) -> list[control.Finding]:
    pack = stand([[0.0, 2700.0], [6000.0, 9000.0]], elements)
    pack.views[0].lines.append(line("К-1", "T-EOM-CAB", "cable", pts, laid_in="л.СТ"))
    return control.check_laying([pack], {"drop_marks": "^ВРУ-"})


def test_cable_in_plate_sleeve_is_laid() -> None:
    long = [sleeve(4350, 2900)]  # гильза и по 200 мм от её концов закрывают весь разрыв
    path: list[list[float]] = [[40, 0, 100], [40, 0, 8900]]
    assert laying(long, path) == []
    assert laying([], path)
    assert laying(long, [[40, 120, 100], [40, 120, 8900]])  # в плите мимо своей гильзы


def test_open_drop_to_a_panel_is_not_bare() -> None:
    panel: Json = {"id": "П", "type": "equipment", "mark": "ВРУ-К9", "pos": [3000, 0, 1000]}
    panel |= {"axis": [1000, 0, 0], "w_mm": 800, "length_mm": 450, "h_mm": 2000}
    drop: list[list[float]] = [[3000, 0, 2000], [3000, 0, 4000]]
    assert laying([panel], drop) == []
    assert laying([panel | {"mark": "ЩО-1"}], drop)
    assert laying([panel], [[3000, 0, 2300], [6000, 0, 2300]])  # вбок от панели - открыто


def run(a: control.Pt, b: control.Pt, half: float = 0.0) -> control.Run:
    return (a, b, half, half, "x")


def test_gap_of_a_slanted_run_is_measured_where_they_are_side_by_side() -> None:
    straight = run((0, 0, 0), (2000, 0, 0))
    slanted = run((0, 250, 0), (12000, -550, 0))  # на общем ходе просвет 117, дальше нуль
    together, gap = control.side_by_side(straight, slanted)
    assert together == pytest.approx(2000)
    assert gap == pytest.approx(250 - 800 / 6)
    crossed = control.side_by_side(run((0, 0, 0), (12000, 0, 0)), slanted)
    assert crossed[1] == 0


def test_drops_are_measured_in_plan() -> None:
    pipe: control.Drop = ((0, 0, 0), (0, 0, 3000), 10, 10, "a", None)
    tray: control.Drop = ((200, 0, 1000), (200, 0, 5000), 150, 50, "b", (1, 0, 0))
    assert control.drops_apart(pipe, tray) == (2000, 140)  # к трубе стояк открытой стороной
    aside: control.Drop = (*tray[:5], (0, 1, 0))
    assert control.drops_apart(pipe, aside) == (2000, 40)


def test_mains_inside_low_current_package_is_power(tmp_path: Path) -> None:
    packs, mains = good(), [{"product": "cable.ppgng-hf.3x1.5"}]
    lines = packs["K9_H"]["lines"]
    lines += [
        line("U-2", "T-SS-NET", "pipe", [[9000, 480, 2800], [9000, 480, 9000]], dn_mm=16),
        line(
            "220-1",
            "T-SS-NET",
            "pipe",
            [[9000, 520, 2850], [9000, 520, 9000]],
            dn_mm=16,
            contents=mains,
        ),
    ]
    config = {**CONFIG, "power_cable": r"^cable\.ppg"}
    for conf, count in ((config, 1), (CONFIG, 0)):
        write(tmp_path, packs, conf)
        read = [control.read_package(p) for p in sorted((tmp_path / "packs").glob("*.zip"))]
        found = control.check_gap(read, conf)
        assert len([f for f in found if f.package == "K9" and "K9_H и K9_H" in f.subject]) == count


def test_partition_belongs_to_its_box() -> None:
    pts: tuple[control.Pt, ...] = ((0, 0, 2500), (5000, 0, 2500))
    box = control.Body("K9_A", "кор.1", "box", pts, 345, 150)
    wall = control.Body("K9_A", "пер.1", "box", pts, 37.5, 75, None, True)
    assert control.boxed(wall, box)
    assert not control.boxed(box, wall)
    aside = tuple((x, y + 320, z) for x, y, z in pts)
    assert not control.boxed(control.Body("K9_A", "пер.2", "box", aside, 37.5, 75, None, True), box)
    plain = control.Body("K9_A", "кор.2", "box", pts, 37.5, 75)
    assert not control.boxed(plain, box)


def test_rule_waits_for_its_package(tmp_path: Path) -> None:
    """Новый код строки: правило молчит, пока пакет не назван исправленным, потом сверяет."""
    rules: list[Json] = [
        {"name": "короб", "packages": "K9_A", "row": "^KOROB-290X300-A$", "since": "korob"},
        {"name": "лоток", "packages": "K9_A", "row": "^LOTOK$"},
    ]
    (tmp_path / "stroki-02.json").write_text(json.dumps({"lengths": rules}), encoding="utf-8")
    config = tmp_path / "object.json"

    def active(fixed: Json) -> list[object]:
        config.write_text(json.dumps({"fixed": fixed}), encoding="utf-8")
        loaded = control.load_config(config)["lengths"]
        assert isinstance(loaded, list)
        return [rule["name"] for rule in loaded]

    assert active({}) == ["лоток"]
    assert active({"korob": ["K9_B"]}) == ["лоток"]
    assert active({"korob": ["K9_A"]}) == ["короб", "лоток"]


def tube_box(pipes: list[Json], note: str, **more: object) -> list[control.Finding]:
    """Короб 390×260 вдоль X от 0 до 3000 и трубы пакета K9_D; гость - из K9_E."""
    box = line("кор.КД", "T-EOM-FEED-AC", "box", [[0, 0, 2870], [3000, 0, 2870]], **more)
    box |= {"w_mm": 390, "h_mm": 260, "note": note}
    own = [box, *(p for p in pipes if p["layer"] != "GUEST")]
    guests = [p for p in pipes if p["layer"] == "GUEST"]
    packs = [
        control.Package(name, [], [], [control.View("v", ["2"], lines, [], {})])
        for name, lines in (("K9_D", own), ("K9_E", guests))
    ]
    return control.check_clash(packs, {})


def tube(ident: str, pts: list[list[float]], layer: str = "T-EOM-FEED-AC", dn: int = 25) -> Json:
    return line(ident, layer, "pipe", pts, dn_mm=dn)


def test_pipes_named_by_their_box_are_not_a_clash() -> None:
    note = "лестничная клетка: внутри 2 труб Ø25 в держателях, лотка нет"
    a = tube("КД.1", [[-900, -60, 2855], [3900, -60, 2855]])
    b = tube("КД.2", [[-900, 60, 2855], [3200, 60, 2855], [3200, 900, 2855]])
    assert tube_box([a, b], note) == []
    assert tube_box([a, b], "лоток 200×100")  # пометки о трубах нет
    assert tube_box([a, b, tube("КД.3", [[-900, 0, 2855], [3900, 0, 2855]])], note)  # лишняя
    named = [{"mark": "КД.1", "product": "c", "count": 1}]
    found = tube_box([a, b], note, contents=named)
    assert len(found) == 1 and "КД.2" in found[0].where


def test_foreign_pipe_through_a_tube_box_is_a_clash() -> None:
    note = "внутри 1 трубы Ø25 в держателях"
    a = tube("КД.1", [[-900, -60, 2855], [3900, -60, 2855]])
    assert tube_box([a], note) == []
    along = tube("Ч", [[-900, 60, 2855], [3900, 60, 2855]], layer="GUEST")
    across = [[1500.0, -900.0, 2855.0], [1500.0, 900.0, 2855.0]]
    for guest in (along, tube("Ч", across, layer="GUEST"), tube("КД.9", across)):
        found = [f for f in tube_box([a, guest], note) if "короб" in f.subject]
        assert len(found) == 1 and str(guest["id"]) in found[0].where
    side = tube("КД.1", [[1500, 900, 2855], [1500, -60, 2855], [3900, -60, 2855]])
    assert tube_box([side], note)  # вошла через стенку
    assert tube_box([tube("КД.1", [[-900, -150, 2855], [3900, -150, 2855]])], note)  # в стенке
    assert tube_box([tube("КД.1", [[-900, 0, 2780], [3900, 0, 2780]])], note)  # в дне
