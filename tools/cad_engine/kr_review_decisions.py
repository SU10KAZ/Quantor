"""Проверка решений по неизменяемому перечню замечаний этой сборки."""

import argparse
import json
import math
from pathlib import Path


def decisions(index, journal, pages):
    if (
        not isinstance(journal, dict)
        or journal.get("schema") != "quantor.review.sections.v1"
        or not all(isinstance(journal.get(t), list) for t in ("items", "issues"))
    ):
        raise ValueError("Неверная версия журнала")
    known = {r["id"]: r for r in index}
    if not known or len(known) != len(index):
        raise ValueError("Неверный перечень")
    output = []
    for category in ("items", "issues"):
        for record in journal[category]:
            if not isinstance(record, dict) or record.get("accepted") is not False:
                raise ValueError("Допустим только черновик")
            key = record.get("id")
            source = known.pop(key, None) if isinstance(key, str) else None
            if (
                not source
                or {
                    k: v for k, v in record.items() if k not in ("accepted", "decision")
                }
                != source
            ):
                raise ValueError("Замечание повторено или источник изменился")
            height = source["type"] in ("sample", "conflict", "change", "blocked")
            if height != (category == "items"):
                raise ValueError("Неверный раздел")
            decision = record.get("decision")
            if decision is None:
                continue
            if not isinstance(decision, dict):
                raise ValueError("Неверное решение")  # noqa: TRY004 — единая ошибка входных данных
            result = decision.get("result")
            if result == "pending":
                continue
            note = decision.get("note")
            if (
                result not in ("same", "change", "missing")
                or not isinstance(note, str)
                or not note.strip()
                or len(note) > 800
            ):
                raise ValueError("Нет основания")
            mm = decision.get("mm")
            if height and result == "change":
                if (
                    type(mm) is not int
                    or not 1 <= mm <= 100000
                    or mm == source["z1"] - source["z0"]
                ):
                    raise ValueError("Неверная высота")
            elif mm is not None:
                raise ValueError("Лишняя высота")
            sheet = decision.get("sheet", source["key"])
            if (
                not isinstance(sheet, str)
                or sheet.split("/")[0] != source["key"].split("/")[0]
                or pages.get(sheet, {}).get("sha") != source["sha"]
            ):
                raise ValueError("Лист другого тома")
            area = decision.get("extent")
            if area is not None and (
                not isinstance(area, list)
                or len(area) != 4
                or not all(
                    type(v) in (float, int) and abs(v) < 1e7 and math.isfinite(v)
                    for v in area
                )
                or min(area[2:]) <= 0
            ):
                raise ValueError("Неверная рамка")
            output.append(
                {
                    **source,
                    "note": note.strip(),
                    "result": result,
                    "height_mm": mm,
                    "sheet": sheet,
                    "extent": area,
                    "accepted": False,
                }
            )
    if known:
        raise ValueError("Неполный журнал")
    return sorted(output, key=lambda r: r["id"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("index", "journal", "pages"):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    print(
        json.dumps(
            decisions(
                *(
                    json.loads(p.read_bytes())
                    for p in (args.index, args.journal, args.pages)
                )
            ),
            ensure_ascii=False,
        )
    )
