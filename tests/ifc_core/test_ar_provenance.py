"""Источники параметров АР и состав модели в профиле Москвы."""

from dataclasses import replace
from pathlib import Path
from typing import cast

import pytest

from tools.ifc_core import ParameterProvenance, map_cad_value_source
from tools.ifc_core._rv12_entities import RV12_ENTITIES
from tools.ifc_core.contracts import ResolutionSource
from tools.ifc_core.moscow_profile import (
    INVENTORY_TYPES,
    MAX_ENTITY_COUNTS,
    check_moscow_ifc,
)

from .test_contracts_and_pipeline import run, zone
from .test_moscow_profile import make_ifc, save


@pytest.mark.parametrize(
    "field",
    ["opening_height_mm", "sill_mm", "material", "door_type", "stair_geometry"],
)
def test_ar_parameter_assumption_prevents_completion(field: str) -> None:
    values: dict[str, ResolutionSource] = {field: "skill_assumption"}
    provenance = ParameterProvenance(storey="confirmed", **values)
    assert provenance.sources() == ("confirmed", "skill_assumption")
    candidate = replace(zone("S"), kind="door", parameter_sources=provenance)
    output = run(candidate)
    assert not output.build.review_queue
    assert output.build.skill_assumption_count == 1
    assert not output.build.complete and not output.quantities
    with pytest.raises(ValueError, match="skill_assumption"):
        replace(output.build, complete=True)

    values[field] = cast(ResolutionSource, "unknown")
    with pytest.raises(ValueError, match="resolution_source"):
        ParameterProvenance(**values)


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("manual", "confirmed"),
        ("observed", "auto_parsed"),
        ("document", "auto_parsed"),
        ("facade", "auto_parsed"),
        ("derived", "rule_derived"),
        ("derived_stack", "rule_derived"),
        ("ai_resolved", "ai_resolved"),
        ("ai_coordination", "ai_resolved"),
        ("assumption", "skill_assumption"),
        ("norm_assumption", "skill_assumption"),
        ("inferred", "skill_assumption"),
        ("default", "skill_assumption"),
    ],
)
def test_cad_source(source: str, expected: ResolutionSource) -> None:
    assert map_cad_value_source(source) == expected


@pytest.mark.parametrize("source", ["", "manual ", "confirmed", "unknown"])
def test_unknown_cad_source_is_rejected(source: str) -> None:
    with pytest.raises(ValueError):
        map_cad_value_source(source)


def test_ar_inventory_survives_unknown_type_limit(tmp_path: Path) -> None:
    names = ("IfcDoor", "IfcWindow", "IfcStair", "IfcStairFlight", "IfcSpace")
    inventory = dict(INVENTORY_TYPES)
    for name in names:
        assert inventory[name] == (name.upper(),)
        assert name.upper() in RV12_ENTITIES

    # Даже после исчерпания лимита неизвестных типов сканер считает все классы АР.
    unknown = [f"IFCUNKNOWN{i}()" for i in range(MAX_ENTITY_COUNTS)]
    records = [f"{name.upper()}()" for name in names] + ["IFCDOOR()"]
    path = save(tmp_path, make_ifc(*unknown, *records))
    report = check_moscow_ifc(path, run_ifcopenshell_validate=False)
    assert report.spf_ok and report.entity_counts_truncated and not report.entities_ok
    counts = dict(report.entity_counts)
    known = RV12_ENTITIES.union(*inventory.values())
    assert len(counts.keys() - known) == MAX_ENTITY_COUNTS - len(known)
    assert [counts[name.upper()] for name in names] == [2, 1, 1, 1, 1]
