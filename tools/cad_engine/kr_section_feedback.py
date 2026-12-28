"""Журнал ручной сверки → воспроизводимые примеры, без изменения геометрии."""

import argparse
import json
from pathlib import Path

from kr_review_files import read_group
from kr_support_trial import trial


def examples(journal, groups):
    if (
        not isinstance(journal, dict)
        or journal.get("schema") != "quantor.review.sections.v1"
        or not isinstance(journal.get("items"), list)
    ):
        raise ValueError("Неверный формат журнала")
    seen = set()
    out = []
    for item in journal["items"]:
        if not isinstance(item, dict) or item.get("accepted") is not False:
            raise ValueError("Нужен черновик")
        gid = item.get("gid")
        if not isinstance(gid, str) or not gid or gid in seen:
            raise ValueError("Неверный или повторный GlobalId")
        seen.add(gid)
        entry = item.get("decision")
        if entry is None:
            continue
        if not isinstance(entry, dict):
            raise ValueError("Ошибка в записи")  # noqa: TRY004 — единая ошибка входных данных
        result = entry.get("result")
        if result == "pending":
            continue
        note = entry.get("note")
        if (
            result not in ("same", "change", "missing")
            or not isinstance(note, str)
            or not note.strip()
            or len(note) > 800
        ):
            raise ValueError("Укажите результат и основание")
        group = item.get("group")
        if not isinstance(group, str) or group not in groups:
            raise ValueError("Не найдена группа")
        meta, rows, shapes, index = groups[group]
        r = index.get(gid)
        if (
            not r
            or r["kind"]
            not in ("vertical", "monolith_column", "monolith_wall", "monolith_pylon")
            or any(item.get(k) != r[k] for k in ("tag", "view", "z0", "z1"))
            or any(
                item.get(k) != meta[f]
                for k, f in [
                    ("sha", "source_sha256"),
                    ("masks", "masks_sha256"),
                    ("revision", "revision_id"),
                ]
            )
        ):
            raise ValueError("Сверка относится к другому источнику или телу")
        height = entry.get("mm")
        check = None
        if result == "change":
            if (
                type(height) is not int
                or not 0 < height <= 10**7
                or height == r["z1"] - r["z0"]
            ):
                raise ValueError("Нужна новая положительная высота в мм")
            if r["kind"] == "vertical":
                check = trial(rows, shapes, gid, r["z0"] + height)
        elif height is not None:
            raise ValueError("Высота указана без правки")
        out.append(
            {
                "group": group,
                "gid": gid,
                "revision": meta["revision_id"],
                "sha": meta["source_sha256"],
                "masks": meta["masks_sha256"],
                "tag": r["tag"],
                "result": result,
                "note": note.strip(),
                "height_mm": height,
                "geometry": check,
                "accepted": False,
            }
        )
    return sorted(out, key=lambda a: a["gid"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("journal", type=Path)
    parser.add_argument("ifc", nargs="+", type=Path)
    args = parser.parse_args()
    groups = {}
    for path in args.ifc:
        meta, rows, shapes = read_group(path)
        key = meta["group"]
        if key in groups:
            raise ValueError("Повтор группы")
        groups[key] = (meta, rows, shapes, {r["gid"]: r for r in rows})
    print(
        json.dumps(
            examples(json.loads(args.journal.read_bytes()), groups), ensure_ascii=False
        )
    )


if __name__ == "__main__":
    main()
