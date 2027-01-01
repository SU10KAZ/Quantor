"""Региональные оси КР. Резерв для прямой сетки с подстрочными индексами на схеме плит."""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    import pymupdf
    from cad_monolith.params import Params
    from monolith_axis_series import Series
    from monolith_view_masks import Grid


def _grid(
    series: list[Series],
    lines: dict[bool, list[float]],
    tolerance: float,
    printed: list[int],
) -> Grid | None:
    """Ровно две перпендикулярные серии одного корпуса. Наклонные оси не распрямляем."""
    from monolith_axis_series import scale_candidate

    straight = [s for s in series if s.angle in (0, 90)]
    if (
        len(straight) != 2
        or {s.angle for s in straight} != {0, 90}
        or len({s.suffix for s in straight}) != 1
        or any(len(s.controls) < 2 for s in straight)
        or scale_candidate(series, printed) is None
    ):
        return None
    x, y = sorted(straight, key=lambda s: s.angle)
    if x.positions.keys() & y.positions.keys():
        return None
    for axis in straight:
        for center in axis.positions.values():
            if not any(abs(pos - center) <= tolerance for pos in lines[axis.angle == 90]):
                return None
    return {"x_pt": x.positions, "y_pt": y.positions, "rotation_deg": 0}


def recover(page: pymupdf.Page, params: Params, record: dict[str, Any]) -> bool:
    """Один план без исходной сетки. Масштаб и маски проверяет обычный проход по видам."""
    import monolith_axis_scale as engine
    from cad_monolith import axes, mark_grid
    from monolith_axis_series import inspect
    from monolith_view_masks import composite_marks, slab_title, window

    views = record["diagnostics"].get("region_candidates", [])
    if (
        not views
        or record["sheet"]["kind"] is not None
        or any(v.get("axes") or v.get("building_axes") or v.get("marker_warnings") for v in views)
    ):
        return False
    text = page.get_text()
    title = slab_title(text)
    if not title or title[0] != "horizontal" or not composite_marks(text):
        return False
    bounds = [window(page, v["bounds_norm"]) for v in views]
    regions = inspect(page, bounds)
    named = [i for i, series in enumerate(regions) if series]
    if len(named) != 1:
        return False
    (i,) = named
    win = bounds[i]
    tracks: axes.DashTracks = {}
    axes.snap_axes(
        axes.Axes({}, {}, [], []), page.get_drawings(), params, clip_pt=win, tracks=tracks
    )
    lines: dict[bool, list[float]] = {False: [], True: []}
    for (horizontal, pos), total in mark_grid._line_totals(tracks).items():
        if total > params.num("axis_snap_total_min_pt"):
            lines[horizontal].append(pos)
    grid = _grid(
        regions[i],
        lines,
        1 / params.num("axis_snap_round_div"),
        engine.local_printed(page, win, params),
    )
    if grid is None:
        return False
    views[i].pop("reason", None)
    views[i].update(
        axes=grid,
        line_confirmed_marks=sorted(grid["x_pt"].keys() | grid["y_pt"].keys()),
    )
    return True


def main() -> int:
    parser = argparse.ArgumentParser(add_help=False)
    parser.add_argument("--pdf", type=Path, required=True)
    parser.add_argument("--params", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    root = Path(sys.argv[1])
    argv = sys.argv[2:]
    args, _ = parser.parse_known_args(argv)
    sys.path[:0] = [str(root), str(Path(__file__).resolve().parent)]
    import pymupdf
    from cad_monolith.cli import main as generate
    from cad_monolith.params import load_params

    status = generate(argv)
    if status:
        return status
    path = args.out / "monolith_pages.json" if args.out.is_dir() else args.out
    data = json.loads(path.read_bytes())
    params = load_params(args.params)
    with args.pdf.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    if data["source"]["pdf_sha256"] != digest or data["params"]["sha256"] != params.sha256:
        raise ValueError("different_input")
    changed = False
    with pymupdf.open(args.pdf) as pdf:
        for record in data["pages"]:
            changed |= recover(pdf[record["page"] - 1], params, record)
    if changed:
        path.write_text(json.dumps(data, ensure_ascii=False, allow_nan=False), encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
