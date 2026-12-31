"""Сопоставление элементов стадии П с reference.v1.jsonl без чтения IFC."""

from __future__ import annotations

import argparse
import json
import math
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .axis_registration import FrameRegistration, transform_stage_elements
from .error_classifier import MatchRecord, MatchStatus
from .reference_normalizer import (
    NormalizedReferenceElement,
    Point,
    read_reference_jsonl,
)
from .skill_registry import _load_object


@dataclass(frozen=True, slots=True)
class StagePElement:
    element_key: str
    kind: str
    mark: str
    storey: str | None
    bbox_min_mm: Point
    bbox_max_mm: Point
    axes: tuple[str, ...] = ()
    thickness_mm: float | None = None
    evidence_present: bool = False
    parameters_mm: dict[str, float] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.parameters_mm:
            values = {"bottom_mm": self.bbox_min_mm[2], "top_mm": self.bbox_max_mm[2]}
            if self.thickness_mm is not None:
                values["thickness_mm"] = self.thickness_mm
            object.__setattr__(self, "parameters_mm", values)


@dataclass(frozen=True, slots=True)
class _Candidate:
    stage: StagePElement
    reference: NormalizedReferenceElement
    score: float
    iou: float
    distance_mm: float
    axis_match_ok: bool


def _center(low: Point, high: Point) -> Point:
    return (low[0] + high[0]) / 2, (low[1] + high[1]) / 2, (low[2] + high[2]) / 2


def _iou_2d(a: Point, b: Point, c: Point, d: Point) -> float:
    dx = max(0.0, min(b[0], d[0]) - max(a[0], c[0]))
    dy = max(0.0, min(b[1], d[1]) - max(a[1], c[1]))
    intersection = dx * dy
    area_a = (b[0] - a[0]) * (b[1] - a[1])
    area_b = (d[0] - c[0]) * (d[1] - c[1])
    return intersection / (area_a + area_b - intersection) if intersection > 0 else 0.0


def _candidate(
    stage: StagePElement, ref: NormalizedReferenceElement, tolerance_mm: float
) -> _Candidate | None:
    a, b = stage.bbox_min_mm, stage.bbox_max_mm
    c, d = ref.bbox_min_mm, ref.bbox_max_mm
    if c is None or d is None:
        return None
    iou = _iou_2d(a, b, c, d)
    if iou == 0:
        return None
    storey = ref.actual_storey_by_z or ref.container_storey
    z_gap = max(a[2], c[2]) - min(b[2], d[2])
    if not (stage.storey and storey) and z_gap > tolerance_mm:
        return None

    # Основной признак — пересечение в плане. Разница в размерах снижает
    # оценку плавно, чтобы расхождение осталось доступно классификатору.
    distance = math.dist(_center(a, b), ref.centroid_mm or _center(c, d))
    z_delta_mm = abs(c[2] - a[2])
    scale = max(tolerance_mm, 1.0)
    score = 0.5 * iou + 0.2 / (1 + distance / max(math.dist(a, b), scale))
    score += 0.1 / (1 + z_delta_mm / scale)
    if stage.thickness_mm is not None and ref.thickness_mm is not None:
        thickness_delta_mm = abs(ref.thickness_mm - stage.thickness_mm)
        score += 0.05 / (1 + thickness_delta_mm / scale)
    axis_ok = not (stage.axes and ref.axes) or not set(stage.axes).isdisjoint(ref.axes)
    if stage.axes and ref.axes:
        score += 0.1 if axis_ok else -0.1
    if stage.mark and stage.mark == ref.name:
        score += 0.05
    return _Candidate(stage, ref, score, iou, distance, axis_ok)


def _parameters(ref: NormalizedReferenceElement) -> dict[str, float]:
    values: dict[str, float] = {}
    if ref.bbox_min_mm is not None and ref.bbox_max_mm is not None:
        values["bottom_mm"] = ref.bbox_min_mm[2]
        values["top_mm"] = ref.bbox_max_mm[2]
    if ref.thickness_mm is not None:
        values["thickness_mm"] = ref.thickness_mm
    if ref.overall_width_mm is not None:
        values["overall_width_mm"] = ref.overall_width_mm
    if ref.overall_height_mm is not None:
        values["overall_height_mm"] = ref.overall_height_mm
    if len(ref.openings_mm) == 1:
        for key, value in ref.openings_mm[0].items():
            values[f"opening_{key}"] = value
    return values


def _record(
    status: MatchStatus,
    tolerance_mm: float,
    stage: StagePElement | None = None,
    ref: NormalizedReferenceElement | None = None,
    pair: _Candidate | None = None,
) -> MatchRecord:
    if stage is not None:
        key, kind, storey = stage.element_key, stage.kind, stage.storey
    elif ref is not None:
        key, kind = f"ifc:{ref.global_id}", ref.kind
        storey = ref.actual_storey_by_z or ref.container_storey
    else:
        raise ValueError("Нет элемента для сопоставления")
    left = dict(stage.parameters_mm) if stage else {}
    right = _parameters(ref) if ref else {}
    return MatchRecord(
        element_key=key,
        match_status=status,
        kind=kind,
        storey=storey,
        stage_p_present=stage is not None,
        ifc_present=ref is not None,
        stage_p_evidence_present=stage.evidence_present if stage else False,
        ifc_valid_solid=ref.solid_valid if ref else False,
        axis_match_ok=pair.axis_match_ok if pair else True,
        stage_p_mm=left,
        ifc_mm=right,
        parameter_diffs={k: right[k] - left[k] for k in sorted(left.keys() & right)},
        ifc_defect_codes=ref.bim_defect_codes if ref else (),
        tolerance_mm=tolerance_mm,
        reference_global_id=ref.global_id if ref else None,
        iou_2d=pair.iou if pair else None,
        centroid_distance_mm=pair.distance_mm if pair else None,
    )


def match_stage_to_reference(
    stage_p: Iterable[StagePElement],
    reference: Iterable[NormalizedReferenceElement],
    *,
    tolerance_mm: float = 10.0,
    ambiguity_margin: float = 0.05,
    registration: FrameRegistration | None = None,
) -> tuple[MatchRecord, ...]:
    """Выбирать сильнейшую свободную пару. Неоднозначная строка не занимает эталон."""
    if not all(math.isfinite(v) and v >= 0 for v in (tolerance_mm, ambiguity_margin)):
        raise ValueError("Недопустимый допуск сопоставления")
    if registration is not None:
        stage_p = transform_stage_elements(stage_p, registration)
    groups: dict[str, dict[str | None, list[NormalizedReferenceElement]]] = defaultdict(
        dict
    )
    remaining: dict[str, NormalizedReferenceElement] = {}
    for ref in reference:
        if ref.global_id in remaining:
            raise ValueError("Повтор GlobalId")
        remaining[ref.global_id] = ref
        storey = ref.actual_storey_by_z or ref.container_storey
        groups[ref.kind].setdefault(storey, []).append(ref)

    rows: dict[str, MatchRecord] = {}
    pairs: list[_Candidate] = []
    ranked: dict[str, list[_Candidate]] = {}
    for stage in stage_p:
        key = stage.element_key
        if key in ranked:
            raise ValueError("Повтор element_key")
        ranked[key] = []
        for level, refs in groups[stage.kind].items():
            if stage.storey and level and stage.storey != level:
                continue
            for ref in refs:
                candidate = _candidate(stage, ref, tolerance_mm)
                if candidate is not None:
                    pairs.append(candidate)
        rows[key] = _record("stage_p_only", tolerance_mm, stage)

    pairs.sort(key=lambda p: (-p.score, p.stage.element_key, p.reference.global_id))
    for pair in pairs:
        ranked[pair.stage.element_key].append(pair)
    for pair in pairs:
        stage, ref = pair.stage, pair.reference
        key = stage.element_key
        if key not in ranked or ref.global_id not in remaining:
            continue
        options = ranked.pop(key)
        free = (p for p in options if p.reference.global_id in remaining)
        second = next((p for p in free if p is not pair), None)
        if second and pair.score - second.score < ambiguity_margin:
            rows[key] = _record("ambiguous", tolerance_mm, stage)
            continue
        rows[key] = _record("matched", tolerance_mm, stage, ref, pair)
        del remaining[ref.global_id]

    result = list(rows.values())
    result.extend(
        _record("reference_only", tolerance_mm, ref=ref) for ref in remaining.values()
    )
    return tuple(sorted(result, key=lambda row: row.element_key))


match_stage_elements = match_stage_to_reference


def match_record_to_dict(record: MatchRecord) -> dict[str, object]:
    data = asdict(record)
    data["ifc_defect_codes"] = list(record.ifc_defect_codes)
    return data


def write_matches_jsonl(path: Path, records: Iterable[MatchRecord]) -> None:
    with path.open("w", encoding="utf-8", newline="\n") as stream:
        for row in sorted(records, key=lambda item: item.element_key):
            json.dump(
                match_record_to_dict(row),
                stream,
                ensure_ascii=False,
                sort_keys=True,
                allow_nan=False,
            )
            stream.write("\n")


def read_matches_jsonl(path: Path) -> tuple[MatchRecord, ...]:
    rows: list[MatchRecord] = []
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            raw = json.loads(line)
            raw["ifc_defect_codes"] = tuple(raw.get("ifc_defect_codes", ()))
            rows.append(MatchRecord(**raw))
    return tuple(sorted(rows, key=lambda row: row.element_key))


def _read_stage_p(path: Path) -> Iterable[StagePElement]:
    with path.open(encoding="utf-8") as stream:
        for line in stream:
            raw = json.loads(line)
            raw["axes"] = tuple(raw.get("axes", ()))
            raw["bbox_min_mm"] = tuple(raw["bbox_min_mm"])
            raw["bbox_max_mm"] = tuple(raw["bbox_max_mm"])
            yield StagePElement(**raw)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stage-p", type=Path, required=True)
    parser.add_argument("--reference", type=Path, required=True)
    parser.add_argument("--registration-json", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    registration = None
    if args.registration_json is not None:
        registration = FrameRegistration.from_dict(
            _load_object(args.registration_json.read_text(encoding="utf-8"))
        )
    rows = match_stage_elements(
        _read_stage_p(args.stage_p),
        read_reference_jsonl(args.reference),
        registration=registration,
    )
    write_matches_jsonl(args.out, rows)


if __name__ == "__main__":
    main()
