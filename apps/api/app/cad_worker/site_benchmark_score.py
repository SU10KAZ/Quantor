"""Локальная сверка снимка с независимой разметкой. Не часть контракта API."""

from __future__ import annotations

from collections import Counter
from fractions import Fraction
from itertools import pairwise
from math import fsum, isfinite
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.contracts.cad_slab_preview import CadMaskSiteRead
from app.services.cad_slab_preview import Digest, ViewKey
from app.services.geometry.validity import validate_polygon

type Name = Annotated[str, Field(min_length=1, max_length=256)]
type Minutes = Annotated[float, Field(ge=0)]
# JSON-массивы после json.loads остаются списками; скаляры внутри — строгие.
type Key = Annotated[tuple[Name, int], Field(strict=False)]
type ScaleMap = dict[Name, Annotated[float, Field(gt=0)] | None]
type Point = Annotated[tuple[float, float], Field(strict=False)]
type Ring = list[Point]
type Parts = list[Annotated[list[Ring], Field(min_length=1)]]
type Edge = tuple[tuple[int, int], tuple[int, int]]


class _Record(BaseModel):
    model_config = ConfigDict(
        strict=True,
        extra="forbid",
        allow_inf_nan=False,
        str_strip_whitespace=True,
        revalidate_instances="always",
    )


class Level(_Record):
    grid: Name
    floor: int
    view: ViewKey
    top_mm: int
    thickness_mm: int | None = Field(gt=0)
    slabs_m: Parts | None
    vertical_view: ViewKey | None
    verticals_m: Parts | None
    # Целевой этаж в той же сетке и отметка низа его плиты.
    link: Annotated[tuple[int, int], Field(strict=False)] | None
    sources: list[Name] | None

    @property
    def key(self) -> Key:
        return self.grid, self.floor


class Expected(Level):
    link_checked: bool
    volume_m3: float | None = Field(gt=0)


class Observed(Level):
    accepted: bool = False
    residual_mm: float | None = Field(default=None, ge=0)


class Truth(_Record):
    pdf: Digest
    project: Name
    discipline: Literal["AR", "KR"]
    blind: bool
    scales_mm_per_pt: ScaleMap = Field(default_factory=dict)
    levels: list[Expected] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_levels(self) -> Truth:
        by_key = {row.key: row for row in self.levels}
        if len(by_key) != len(self.levels):
            raise ValueError("Повтор этажа в эталоне")
        for row in self.levels:
            if row.slabs_m == []:
                raise ValueError("Для неизвестной плиты используйте null")
            for name, parts in (("slabs", row.slabs_m), ("verticals", row.verticals_m)):
                for index, part in enumerate(parts or []):
                    if issue := _issue(part):
                        raise ValueError(f"Эталон {row.key} {name}[{index}]: {issue}")
            if row.link:
                floor, z = row.link
                target = by_key.get((row.grid, floor))
                if (
                    not row.link_checked
                    or floor != row.floor + 1
                    or not target
                    or target.thickness_mm is None
                    or target.top_mm - target.thickness_mm != z
                    or z <= row.top_mm
                ):
                    raise ValueError("Недостоверная связь в эталоне")
        return self


class Snapshot(_Record):
    pdf: Digest
    inputs: Digest
    scales_mm_per_pt: ScaleMap = Field(default_factory=dict)
    levels: list[Observed]
    no_model: list[Key] = Field(default_factory=list)
    manual_minutes: Minutes | None = None
    elapsed_minutes: Minutes | None = None
    settings: list[Name] | None = None
    local: bool | None = None
    raw_contours: bool | None = None

    @model_validator(mode="after")
    def validate_refusals(self) -> Snapshot:
        if len(set(self.no_model)) != len(self.no_model) or set(self.no_model).intersection(
            row.key for row in self.levels
        ):
            raise ValueError("Противоречивый no_model")
        return self


def automatic(pdf: Digest, inputs: Digest, scenes: dict[str, CadMaskSiteRead]) -> Snapshot:
    rows = []
    for grid, scene in scenes.items():
        for level in scene.levels:
            # Метка формируется из номера этажа в cad_site_auto, не из порядка или Z.
            prefix = f"К{grid} · этаж "
            if level.grid != grid or not level.label.startswith(prefix):
                raise ValueError("Невозможно определить этаж автосхемы")
            floor = int(level.label.removeprefix(prefix))
            slab = scene.views[level.slab_view]
            vertical = scene.views[level.vertical_view] if level.vertical_view else None
            z = level.vertical_top_mm
            rows.append(
                Observed(
                    grid=grid,
                    floor=floor,
                    view=level.slab_view,
                    top_mm=level.top_mm,
                    thickness_mm=level.thickness_mm,
                    slabs_m=slab.slabs_m,
                    vertical_view=level.vertical_view,
                    verticals_m=vertical.verticals_m if vertical else [],
                    link=(floor + 1, z) if z is not None else None,
                    residual_mm=slab.residual_mm,
                    sources=[],  # Автосхема не подтверждает высоты и примыкания.
                )
            )
    return Snapshot(
        pdf=pdf,
        inputs=inputs,
        levels=rows,
        manual_minutes=0,
        settings=[],
        local=True,
        raw_contours=True,
    )


def _ring(ring: Ring) -> tuple[Edge, ...]:
    """Мультимножество рёбер на сетке 1 мм: не зависит от обхода, начала и замыкания."""
    points = [(round(x * 1000), round(y * 1000)) for x, y in ring]
    edges = [min((a, b), (b, a)) for a, b in pairwise([*points, points[0]]) if a != b]
    if len(edges) < 3:
        raise ValueError("Вырожденное кольцо")
    return tuple(sorted(edges))


def _issue(part: list[Ring]) -> str | None:
    # Помимо бюджета пар ядра ограничиваем вложенность (попарно по отверстиям)
    # и повторное хеширование внешнего контура для каждого выреза.
    if not part or any(not ring for ring in part):
        return "too_few_vertices"
    vertices = sum(map(len, part))
    if vertices > 100_000 or len(part) * vertices > 2_000_000:
        return "too_complex"
    # Допускается ровно одно явное замыкание. Ни округления, ни склейки по ε.
    rings = [r[:-1] if r[0] == r[-1] else r for r in part]
    try:
        issue = validate_polygon(rings[0], rings[1:])
    except (OverflowError, ValueError):
        return "numeric_range"
    if issue:
        return issue.code.value
    try:
        for ring in rings:
            _ring(ring)
    except OverflowError:
        return "numeric_range"
    except ValueError:
        return "degenerate_mm"
    try:
        _net([rings])
    except ValueError:
        return "numeric_range"
    return None


def _checked(parts: Parts | None, name: str, errors: list[str]) -> Parts | None:
    if parts is None:
        return None
    valid: Parts = []
    for part in parts:
        if issue := _issue(part):
            errors.append(f"invalid_{name}:{issue}")
        else:
            valid.append(part)
    return valid


def _count(parts: Parts, kind: str) -> int:
    return sum(len(part) - 1 for part in parts) if kind == "holes" else len(parts)


def _finite(value: float | Fraction) -> float:
    try:
        result = float(value)
    except OverflowError as exc:
        raise ValueError("numeric_range") from exc
    if not isfinite(result) or (not result and value):
        raise ValueError("numeric_range")
    return result


def _area(ring: Ring) -> Fraction:
    # Знаменатели двоичных координат — степени двойки. На общей сетке
    # перенос к первой точке, произведения и сумма точны даже у тонких колец.
    scale = max(c.as_integer_ratio()[1] for point in ring for c in point)

    def units(c: float) -> int:
        n, d = c.as_integer_ratio()
        return n * (scale // d)

    x0, y0 = map(units, ring[0])
    local = [(units(x) - x0, units(y) - y0) for x, y in ring]
    twice = sum(x * v - y * u for (x, y), (u, v) in pairwise(local))
    area = Fraction(abs(twice), 2 * scale * scale)
    if _finite(area) <= 0:
        raise ValueError("numeric_range")
    return area


def _net(parts: Parts) -> Fraction:
    total = Fraction()
    for outer, *holes in parts:
        part = _area(outer) - sum((_area(h) for h in holes), Fraction())
        if _finite(part) <= 0:
            raise ValueError("numeric_range")
        total += part
    _finite(total)
    return total


def _features(parts: Parts, kind: str) -> Counter[object]:
    result: Counter[object] = Counter()
    for part in parts:
        outer = _ring(part[0])
        if kind == "contours":
            result[outer] += 1
        elif kind == "holes":
            for hole in part[1:]:
                result[outer, _ring(hole)] += 1
        else:
            result[outer, tuple(sorted(_ring(h) for h in part[1:]))] += 1
    return result


def ratio(n: float, d: float) -> dict[str, float | None]:
    _finite(n)
    _finite(d)
    return {"numerator": n, "denominator": d, "value": _finite(n / d) if d else None}


def _weight(values: list[float]) -> float:
    try:
        return _finite(fsum(values))
    except OverflowError as exc:
        raise ValueError("numeric_range") from exc


def scale_score(expected: ScaleMap, actual: ScaleMap) -> dict[str, object]:
    """null в эталоне — обязательный отказ, отсутствие ключа — не размечено."""
    if not expected:
        return {"status": "BLOCKED", "reason": "missing_scale_truth"}
    errors = {
        key: _finite(abs(value / base - 1))
        for key, base in expected.items()
        if base is not None and (value := actual.get(key)) is not None
    }
    known = sum(v is not None for v in expected.values())
    false = [
        key
        for key, base in expected.items()
        if actual.get(key) is not None and (base is None or errors[key] > 0.005 + 1e-12)
    ]
    return {
        "status": "MEASURED",
        "coverage": ratio(len(errors), known),
        "within_tolerance": ratio(sum(e <= 0.005 + 1e-12 for e in errors.values()), known),
        "relative_errors": errors,
        "false_confirmations": false,
        "unlabelled": sorted(actual.keys() - expected.keys()),
    }


def score(truth: Truth | None, run: Snapshot, minimum: float = 1) -> dict[str, object]:
    run = Snapshot.model_validate(run)
    if truth is None:
        return {"status": "BLOCKED", "reason": "missing_truth"}
    truth = Truth.model_validate(truth)
    _finite(minimum)
    if truth.pdf != run.pdf:
        raise ValueError("Эталон другого PDF")
    expected = {r.key: r for r in truth.levels}
    counts = Counter(r.key for r in run.levels)
    actual = {r.key: r for r in run.levels if counts[r.key] == 1}
    if set(run.no_model) - expected.keys():
        raise ValueError("Неизвестный этаж no_model")
    n = len(expected)
    accepted = correct = unknown = unconfirmed = wrong_grid = assigned = modeled = 0
    proven: list[float] = []
    volume: list[float] = []
    residuals: list[dict[str, object]] = []
    net: list[dict[str, object]] = []
    reasons: Counter[str] = Counter()
    metrics: dict[str, Counter[str]] = {
        k: Counter(matched=0, missed=0, extra=0, unknown=0)
        for k in ("contours", "holes", "verticals", "links")
    }
    grids: dict[str, set[str]] = {}
    for level in truth.levels:
        grids.setdefault(level.view, set()).add(level.grid)
    for key, ref in expected.items():
        row = actual.get(key)
        errors: list[str] = []
        unchecked: list[str] = []
        if counts[key] > 1:
            errors.append("duplicate")
        elif not row:
            errors.append("no_model" if key in run.no_model else "silent_miss")
        if row and row.view != ref.view:
            errors.append("view")
        elif row:
            assigned += 1
        if row and row.top_mm != ref.top_mm:
            errors.append("top")
        if row:
            if row.residual_mm is None:
                unchecked.append("alignment")
            elif row.residual_mm > 25:
                errors.append("alignment")
        slabs = _checked(row.slabs_m if row else [], "slabs", errors)
        verticals = _checked(row.verticals_m if row else [], "verticals", errors)
        delta = None
        if ref.slabs_m and row and slabs is not None and slabs == row.slabs_m:
            area = _net(ref.slabs_m)
            difference = _net(slabs) - area
            delta = _finite(difference)
            relative = abs(difference) / area
            if relative > 0.01 + 1e-12:
                errors.append("net_area")
            net.append(
                {
                    "key": key,
                    "delta_m2": delta,
                    "abs_relative_error": _finite(relative),
                }
            )
        if ref.thickness_mm is None:
            unchecked.append("thickness")
        elif row and row.thickness_mm != ref.thickness_mm:
            errors.append("thickness")
        if ref.verticals_m is not None and row and row.vertical_view != ref.vertical_view:
            errors.append("vertical_view")
        for kind, wanted, found, original in (
            ("contours", ref.slabs_m, slabs, row.slabs_m if row else []),
            ("holes", ref.slabs_m, slabs, row.slabs_m if row else []),
            ("verticals", ref.verticals_m, verticals, row.verticals_m if row else []),
        ):
            tally = metrics[kind]
            if wanted is None or found is None:
                unchecked.append(kind)
                tally["unknown"] += 1
                continue
            a, b = _features(wanted, kind), _features(found, kind)
            matched = (a & b).total()
            tally["matched"] += matched
            tally["missed"] += (a - b).total()
            # Невалидная часть не совпадает, но остаётся в знаменателе precision.
            tally["extra"] += _count(original or [], kind) - matched
            if a != b:
                errors.append(kind)
        link = row.link if row else None
        if not ref.link_checked:
            unchecked.append("links")
            metrics["links"]["unknown"] += 1
        else:
            target = actual.get((ref.grid, link[0])) if link else None
            expected_target = expected.get((ref.grid, link[0])) if link else None
            valid = (
                link is not None
                and row is not None
                and row.top_mm < link[1]
                and target is not None
                and expected_target is not None
                and target.view == expected_target.view
                and target.top_mm == expected_target.top_mm
                and target.thickness_mm == expected_target.thickness_mm
                and target.thickness_mm is not None
                and target.top_mm - target.thickness_mm == link[1]
            )
            if link != ref.link or (link and not valid):
                errors.append("links")
                metrics["links"]["missed"] += int(ref.link is not None)
                metrics["links"]["extra"] += int(link is not None)
            elif link:
                metrics["links"]["matched"] += 1
        if not errors and not unchecked:
            modeled += 1
        if not ref.sources:
            unchecked.append("sources")
        sourced = bool(row and ref.sources and set(row.sources or []) == set(ref.sources))
        if row and not sourced:
            unconfirmed += 1
            if ref.sources:
                errors.append("sources")
        if ref.volume_m3 is not None:
            volume.append(ref.volume_m3)
            if sourced and not errors and not unchecked:
                proven.append(ref.volume_m3)
        unknown += bool(unchecked)
        if not errors and not unchecked:
            correct += 1
            accepted += bool(row and row.accepted)
        if errors or unchecked:
            reasons.update(errors)
            reasons.update(f"unknown:{field}" for field in unchecked)
            residuals.append(
                {
                    "key": key,
                    "errors": errors,
                    "unknown": unchecked,
                    "net_delta_m2": delta,
                }
            )
    for item in run.levels:
        if item.key not in expected or counts[item.key] > 1:
            extra_errors = ["extra"] if item.key not in expected else []
            _checked(item.slabs_m, "slabs", extra_errors)
            _checked(item.verticals_m, "verticals", extra_errors)
            if extra_errors:
                reasons.update(extra_errors)
                residuals.append({"key": item.key, "errors": extra_errors})
            for kind, parts in (
                ("contours", item.slabs_m),
                ("holes", item.slabs_m),
                ("verticals", item.verticals_m),
            ):
                if parts is not None:
                    metrics[kind]["extra"] += _count(parts, kind)
            metrics["links"]["extra"] += int(item.link is not None)
        if item.view in grids and item.grid not in grids[item.view]:
            wrong_grid += 1
    false = sum(r.accepted for r in run.levels) - accepted
    missing = expected.keys() - counts.keys()
    scales = scale_score(truth.scales_mm_per_pt, run.scales_mm_per_pt)
    within = scales.get("within_tolerance")
    coverage = within["value"] if isinstance(within, dict) else None
    blocked = bool(unknown or coverage is None or scales.get("unlabelled"))
    gate = (
        not false
        and not blocked
        and isinstance(coverage, float)
        and coverage >= 0.95
        and not scales.get("false_confirmations")
        and accepted > 0
        and accepted / n >= minimum
    )
    return {
        "status": "BLOCKED" if blocked else "MEASURED",
        "project": truth.project,
        "discipline": truth.discipline,
        "blind": truth.blind,
        "completeness": ratio(n - len(missing), n),
        "floor_view_matches": ratio(assigned, n),
        "geometry_and_z": ratio(modeled, n),
        "correct": ratio(correct, n),
        "accepted": ratio(accepted, n),
        "project_no_model": not run.levels,
        "no_model": ratio(len(run.no_model), n),
        "silent_misses": len(missing) - len(run.no_model),
        "extra": len(run.levels) - n + len(missing),
        "wrong_grid": wrong_grid,
        "unconfirmed_heights": unconfirmed,
        "false_accepts": false,
        "unchecked_levels": unknown,
        "proven_volume_m3": ratio(_weight(proven), _weight(volume))
        if all(r.volume_m3 is not None for r in truth.levels)
        else None,
        "metrics": metrics,
        "quality": {
            kind: {
                "recall": ratio(t["matched"], t["matched"] + t["missed"]),
                "precision": ratio(t["matched"], t["matched"] + t["extra"]),
            }
            for kind, t in metrics.items()
        },
        "residual_counts": reasons,
        "residuals": residuals,
        "alignment_mm": [(r.key, r.residual_mm) for r in run.levels],
        "scales": scales,
        "scale_accuracy": within,
        "net_area": net,
        "manual_minutes": run.manual_minutes,
        "elapsed_minutes": run.elapsed_minutes,
        "minutes_per_accepted": run.manual_minutes / accepted
        if gate and run.manual_minutes is not None
        else None,
        "settings": run.settings,
        "local": run.local,
        "raw_contours": run.raw_contours,
    }
