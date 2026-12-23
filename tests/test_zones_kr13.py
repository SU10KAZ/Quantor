"""Synthetic adversarial examples, no archived data or PDF required."""

from dataclasses import replace

from shapely.geometry import Polygon

from tools.cad_engine.zones_kr13 import Row, Sheet, Zone, area_issue, audit, propose

BOX = Polygon([(1, 1), (11, 1), (11, 11), (1, 11)])
ROW = Row("A/1", "Комната", 100)
ZONE = Zone(ROW, BOX, "A", "auto")
TARGET = Sheet(
    "revision",
    0,
    (100, 100),
    1000,
    (("A", (3, 4)),),
    (("1", (6, 6)),),
    (),
    (),
    (),
    (ROW,),
)
FIRST = replace(TARGET, page=1, zones=(ZONE,), missing=())
SECOND = replace(FIRST, page=2)
PEERS = [FIRST, SECOND]


def test_two_distinct_pages_same_revision_only() -> None:
    found, refused = propose(TARGET, PEERS)
    assert not refused and found[0].center == (6, 6)
    for bad in (
        FIRST,
        replace(SECOND, page=0),
        replace(SECOND, revision="other"),
        replace(SECOND, mm_pt=1100),
        replace(SECOND, size=(100, 101)),
        replace(SECOND, leaders=(("A", (5, 4)),)),
        replace(SECOND, zones=(replace(ZONE, status="failed"),)),
    ):
        assert not propose(TARGET, [FIRST, bad])[0]


def test_conflicting_witnesses_and_missing_evidence() -> None:
    moved = replace(ZONE, poly=Polygon([(3, 1), (13, 1), (13, 11), (3, 11)]))
    assert (
        propose(TARGET, [FIRST, replace(SECOND, zones=(moved,))])[1]["A/1"]
        == "witness_conflict"
    )
    for bad in (
        replace(TARGET, missing=(ROW, ROW)),
        replace(TARGET, leaders=()),
        replace(TARGET, missing=(replace(ROW, area=None),)),
        replace(TARGET, missing=(replace(ROW, name="Кухня"),)),
        replace(TARGET, circles=(("1", (1, 6)),)),
        replace(TARGET, circles=TARGET.circles * 2),
        replace(TARGET, explicit=(("B/1", (4, 3)),)),
        replace(TARGET, mop=(("03.1", (5, 6)),)),
    ):
        assert not propose(bad, PEERS)[0]


def test_protected_sheet_including_unrelated_edits() -> None:
    other = replace(
        ZONE,
        row=Row("B/1", "Комната", 100),
        apartment="B",
        poly=Polygon([(21, 1), (31, 1), (31, 11), (21, 11)]),
    )
    for source in ("human", "unknown", ""):
        s = replace(TARGET, zones=(replace(other, source=source),))
        assert propose(s, PEERS)[1] == {"A/1": "sheet_locked"}
    assert propose(replace(TARGET, zones=(other,)), PEERS) == propose(TARGET, PEERS)


def test_audit_collisions_and_cross_owner_merge() -> None:
    duplicate = audit(replace(FIRST, zones=(ZONE, ZONE)))
    assert duplicate == [{"duplicate_row", "duplicate_outline"}] * 2
    mixed = replace(ZONE, row=replace(ROW, key="A/1+B/2"))
    assert {"merged", "owner_conflict"} <= audit(replace(FIRST, zones=(mixed,)))[0]
    assert (
        "foreign" in audit(replace(FIRST, circles=FIRST.circles + (("8", (8, 8)),)))[0]
    )
    assert "boundary" in audit(replace(FIRST, circles=(("1", (1, 8)),)))[0]
    assert "missing_anchor" in audit(replace(FIRST, circles=()))[0]
    assert audit(replace(FIRST, circles=(), explicit=(("A/1", (4, 4)),))) == [set()]


def test_mop_and_area_limits() -> None:
    z = replace(ZONE, apartment=None, row=Row("03.2", "Холл", 90))
    s = replace(FIRST, zones=(z,), mop=(("03.2", (4, 4)),), circles=())
    assert audit(s) == [set()]
    assert "mop_conflict" in audit(replace(s, mop=s.mop * 2))[0]
    assert "foreign" in audit(replace(s, circles=FIRST.circles))[0]
    assert area_issue(s, z.row, BOX, False) == "review_area"
    assert area_issue(s, replace(z.row, name="С/у"), BOX, False) is None
    assert area_issue(s, replace(z.row, area=10), BOX, True) == "failed_area"
    assert area_issue(s, replace(z.row, area=float("nan")), BOX, True) == "missing_area"
