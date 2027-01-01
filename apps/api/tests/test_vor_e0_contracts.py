"""Ключи, происхождение и приёмка количеств ВОР на синтетических листах."""

from __future__ import annotations

from dataclasses import replace
from io import StringIO
from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from pydantic import TypeAdapter, ValidationError

from app.api.v1.cad_vor import GroupKeyPath
from app.api.v1.cad_vor_fill import _object_kind
from app.contracts.vor_fill import (
    VorElementContribution,
    VorObjectKind,
    VorObjectRead,
    VorQuantityRead,
    VorReadinessRead,
    VorTraceEntryRead,
    VorTracePageRead,
)
from app.db.base import Base
from app.models.cad_vor import GROUP_KEY_MAX
from app.services import cad_constructions, project_volumes, vor_fill
from app.services.cad_facade_windows import FacadeMatch, merge_manual_heights
from tests.test_cad_constructions_calc import (
    NO_LEVELS,
    construction,
    document,
    opening,
    with_lintel,
)
from tests.test_vor_fill import SOURCE, TYPICAL, group, item, link, objects_by_key

_KEY: TypeAdapter[str] = TypeAdapter(GroupKeyPath)


def test_group_key_migration_follows_clash_decisions_and_reverses_safely() -> None:
    scripts = ScriptDirectory(str(Path(__file__).resolve().parents[1] / "alembic"))
    revision = scripts.get_revision("0072_cad_vor_group_key_128")
    assert revision is not None
    assert revision.down_revision == "0071_cad_clash_decisions"
    assert scripts.get_revision(revision.down_revision) is not None

    buffer = StringIO()
    context = MigrationContext.configure(
        dialect_name="postgresql",
        opts={"as_sql": True, "output_buffer": buffer, "target_metadata": Base.metadata},
    )
    with Operations.context(context):
        revision.module.upgrade()
        revision.module.downgrade()
    sql = buffer.getvalue().lower()
    name = "ck_cad_vor_links_group_key_length"
    assert sql.count(f"drop constraint {name}") == 2
    assert sql.count(f"add constraint {name}") == 2
    assert sql.index("type varchar(128)") < sql.index("char_length(group_key) between 3 and 128")
    assert sql.index("char_length(group_key) between 3 and 64") < sql.index("type varchar(64)")


@pytest.mark.parametrize(
    ("prefix", "kind"),
    [
        ("kr", "kr_monolith"),
        ("infill", "construction"),
        ("lift_door", "lift"),
        ("lift_shaft", "lift"),
        ("stair_flight", "stair"),
        ("stair_landing", "stair"),
        ("facade", "facade"),
    ],
)
def test_extended_group_keys(prefix: str, kind: VorObjectKind) -> None:
    assert GROUP_KEY_MAX == 128
    key = f"{prefix}|wall_1|B-2.5".ljust(GROUP_KEY_MAX, "a")
    assert _KEY.validate_python(key) == key
    assert _object_kind(key) == kind
    assert vor_fill.is_fill_key(key)
    with pytest.raises(ValidationError):
        _KEY.validate_python(key + "a")


@pytest.mark.parametrize(
    "key",
    [
        "masonry|137.5|brick_solid",
        "monolith_wall|200|monolith_concrete|lintel",
        "monolith_pylon|200|",
        "monolith_column|550|",
        "frame_partition|100|",
        "floor_slab|200|",
        "door||900xn",
        "door|0123abcd|900x2100",
        "finish|walls|0123456789",
        "roof|0123456789",
        "wet|0123456789",
        "underground|deck_step|0123456789",
    ],
)
def test_legacy_group_keys(key: str) -> None:
    assert _KEY.validate_python(key) == key


@pytest.mark.parametrize("key", ["kr|", "kr|стена", "door||９00xn", "lift_door|a/b", "other|a"])
def test_invalid_keys(key: str) -> None:
    with pytest.raises(ValidationError):
        _KEY.validate_python(key)


def test_trace_and_readiness_round_trip() -> None:
    contribution = VorElementContribution(
        element_id="wall-1",
        discipline="KR",
        revision_id=SOURCE.revision_id,
        job_id=SOURCE.job_id,
        page_index=0,
        view=1,
        storey_floor=-1,
        bbox_pt=(1.0, 2.0, 3.0, 4.0),
        quantities=[VorQuantityRead(unit="m3", value=1.25)],
        completeness_flags=("unapproved_view",),
    )
    entry = VorTraceEntryRead(
        group_key="kr|wall|200",
        kind="kr_monolith",
        title="Стена",
        contribution=contribution,
        verification_status="review_pending",
        kr_ar_status="kr_confirmed",
    )
    page = VorTracePageRead(total=1, offset=0, limit=10, entries=[entry])
    assert VorTracePageRead.model_validate_json(page.model_dump_json()) == page
    readiness = VorReadinessRead(
        total_objects=1, by_status={"review_pending": 1}, by_flag={"unapproved_view": 1}
    )
    assert VorReadinessRead.model_validate_json(readiness.model_dump_json()) == readiness


def test_window_infill_is_separate_and_uses_the_sheet_multiplier() -> None:
    window = with_lintel(opening("w1", "c1", kind="window", status="no_data"), "monolith")
    doc = document([construction(kind="monolith_column")], [window])
    heights = merge_manual_heights(FacadeMatch(), doc.openings, 900, 2400).heights
    result = cad_constructions.compute_sheet(doc, {}, NO_LEVELS, window_heights=heights)
    sheets = [vor_fill.SheetObjects.from_result(source, result) for source in (SOURCE, TYPICAL)]
    objects = objects_by_key(vor_fill.build_objects(sheets, []))
    infill = objects[_KEY.validate_python("infill|window|n|n")]
    assert infill.kind == _object_kind(infill.group_key)
    assert infill.incomplete and "window_infill_unassigned" in infill.completeness_flags
    assert {q.unit: q.value for q in infill.quantities} == {"m2": 4.5, "m": 5.0, "pcs": 5.0}
    assert [s.label for s in infill.sources] == [SOURCE.label, TYPICAL.label]
    assert all(not o.incomplete for o in objects.values() if o is not infill)


def test_infill_groups_keep_known_thickness_and_material() -> None:
    missing = vor_fill.Missing(infill_count=1, infill_area_m2=1.25)
    specified = replace(missing, infill_thickness_mm=137.5, infill_material="brick_solid")
    sheets = [
        vor_fill.SheetObjects(SOURCE, [], [], None, missing),
        vor_fill.SheetObjects(TYPICAL, [], [], None, specified),
    ]
    assert set(objects_by_key(vor_fill.build_objects(sheets, []))) == {
        "infill|window|n|n",
        "infill|window|137.5|brick_solid",
    }


def test_door_height_source_is_optional_and_specific_to_the_height() -> None:
    doc = document([construction()], [opening("d1", "c1")])
    result = cad_constructions.compute_sheet(doc, {}, NO_LEVELS)
    sheet = vor_fill.SheetObjects.from_result(SOURCE, result)
    key = "door||1000x2100"
    objects = objects_by_key(vor_fill.build_objects([sheet], []))
    assert objects[key].door_height_source == "assumption"
    unknown = replace(sheet, door_height_source=None)
    assert objects_by_key(vor_fill.build_objects([unknown], []))[key].door_height_source is None
    manual = replace(sheet, source=TYPICAL, door_height_source="manual")
    for sheets in ([manual, sheet], [sheet, manual]):
        assert objects_by_key(vor_fill.build_objects(sheets, []))[key].door_height_source is None


def test_missing_split_never_confirms_acceptance() -> None:
    obj = VorObjectRead(
        group_key="masonry|200|",
        kind="construction",
        title="Кладка",
        quantities=[VorQuantityRead(unit="m3", value=10.0)],
        sources=[],
        incomplete=False,
    )
    assert obj.split is None and vor_fill.awaiting(obj)
    assert obj.verification_status is None and obj.completeness_flags == ()
    position = link(obj.group_key, item("Кладка", "м3", 12.0))
    (row,) = vor_fill.compare([position], {obj.group_key: obj})
    assert row.awaiting and row.verification_status == "review_pending"
    assert "split_unavailable" in row.completeness_flags
    assert row.quantor_quantity == 10.0
    assert row.accepted_quantity is None and row.review_quantity is None
    assert row.difference is None and row.difference_percent is None


@pytest.mark.parametrize("pending", [True, False])
@pytest.mark.parametrize("incomplete", [True, False])
def test_difference_requires_complete_accepted_quantities(pending: bool, incomplete: bool) -> None:
    missing = vor_fill.Missing(groups=(("masonry", 200.0, None),) if incomplete else ())
    sheets = [
        vor_fill.SheetObjects(SOURCE, [group(volume=1.125)], [], None, missing),
        vor_fill.SheetObjects(TYPICAL, [group(volume=0.25)], [], None),
    ]
    objects = project_volumes.with_object_split(
        vor_fill.build_objects(sheets, []),
        project_volumes.contributions(sheets, [], []),
        {
            (SOURCE.revision_id, SOURCE.page_index): "done",
            (TYPICAL.revision_id, TYPICAL.page_index): "review" if pending else "done",
        },
    )
    position = link("masonry|200|", item("Кладка", "м3", 2.5))
    (row,) = vor_fill.compare([position], objects_by_key(objects))
    assert row.awaiting == pending and row.incomplete == incomplete
    assert row.accepted_quantity is not None and row.review_quantity is not None
    assert row.accepted_quantity == (1.125 if pending else 2.125)
    assert row.review_quantity == (1.0 if pending else 0.0)
    assert row.quantor_quantity == row.accepted_quantity + row.review_quantity == 2.125
    if pending or incomplete:
        assert row.difference is None and row.difference_percent is None
    else:
        assert row.difference == -0.375 and row.difference_percent == -15.0
