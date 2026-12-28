from collections.abc import Iterable


def _text(row: dict[str, object], field: str) -> str:
    value = row.get(field)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"Некорректное поле {field}")
    return value


def series(rows: Iterable[dict[str, object]]) -> list[dict]:
    groups: dict[
        tuple[str, str, str],
        dict[str, tuple[str, int, int]],
    ] = {}

    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("Ожидался словарь")  # noqa: TRY004 — единая ошибка входных данных
        if _text(row, "code") != "clearance":
            continue

        group = _text(row, "group")
        frame = _text(row, "frame")
        gid = _text(row, "gid")
        view = _text(row, "view")
        side = _text(row, "side")
        if side not in ("bottom", "top"):
            raise ValueError("Некорректное поле side")

        z = row.get("z_mm")
        gap = row.get("gap_mm")
        if type(z) is not int:
            raise ValueError("Некорректное поле z_mm")
        if type(gap) is not int or gap <= 0:
            raise ValueError("Некорректное поле gap_mm")

        faces = groups.setdefault((group, frame, side), {})
        data = (view, z, gap)
        if faces.setdefault(gid, data) != data:
            raise ValueError("Противоречивые данные одного лица")

    result: list[dict] = []

    while groups:
        (group, frame, side), faces = groups.popitem()

        # Все лица с одинаковыми координатами принадлежат одной компоненте.
        points: dict[tuple[int, int], list[tuple[str, str]]] = {}
        for gid, (view, z, gap) in faces.items():
            points.setdefault((z, gap), []).append((gid, view))

        while points:
            start, members = points.popitem()
            stack = [(start, members)]
            z_min = z_max = start[0]
            gap_min = gap_max = start[1]
            views: set[str] = set()
            gids: list[str] = []

            while stack:
                (z, gap), members = stack.pop()
                z_min = min(z_min, z)
                z_max = max(z_max, z)
                gap_min = min(gap_min, gap)
                gap_max = max(gap_max, gap)

                for gid, view in members:
                    gids.append(gid)
                    views.add(view)

                # Каждую координату удаляем при обнаружении и обходим один раз.
                if not points:
                    continue
                for nz in range(z - 2, z + 3):
                    for ng in range(gap - 2, gap + 3):
                        neighbor = (nz, ng)
                        found = points.pop(neighbor, None)
                        if found is not None:
                            stack.append((neighbor, found))

            result.append(
                {
                    "group": group,
                    "frame": frame,
                    "side": side,
                    "z_min": z_min,
                    "z_max": z_max,
                    "gap_min": gap_min,
                    "gap_max": gap_max,
                    "count": len(gids),
                    "views": sorted(views),
                    "gids": sorted(gids),
                }
            )

    result.sort(
        key=lambda item: (
            -item["count"],
            item["group"],
            item["frame"],
            item["side"],
            item["z_min"],
            item["gap_min"],
            item["gids"],
        )
    )
    return result
