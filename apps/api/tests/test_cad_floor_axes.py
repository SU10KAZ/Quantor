import json
import uuid
from unittest.mock import AsyncMock

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.cad_worker import floor_axes, floor_sections
from app.contracts.cad_monolith import MonolithPageFile
from app.contracts.cad_slab_preview import CadMaskVerticalRead
from app.domain import RegionShape
from app.models import DocumentRevision, Region, Sheet
from app.services import (
    cad_floor_axes,
    cad_floor_check,
    cad_floor_openings,
    cad_floor_zones,
    cad_mask_site,
)
from app.services.cad_mask_import import building, publish
from app.services.cad_slab_preview import assemble
from tests.conftest import FakeObjectStorage
from tests.test_cad_mask_site import _page
from tests.test_cad_monolith_api import FLAG_ON, _seed_revision
from tests.test_cad_slab_preview import _data, _snapshot


def test_rotated_axis_requires_unique_choice_by_each_neighbor() -> None:
    page = MonolithPageFile.model_validate(_page(2, 90, 15))
    region = page.diagnostics.region_candidates[0]
    region.building_axes["2"].x_pt["3/2"] = 70
    region.line_confirmed_marks.append("3/2")
    region.marker_warnings.append("3/2: повтор марки")
    frame = cad_mask_site.Projection((100, 100), 100, (0, 0))
    below = cad_mask_site._anchors(page, 1, 100)
    above = cad_mask_site._anchors(page, 1, 100)
    assert ("2", "3/2") not in below[0]
    for ref in (below, above):
        ref[0]["2", "3/2"] = 3000
    centers: cad_floor_axes.Centers = {
        "3/2": [(70, 50, 1), (30, 50, 1), (90, 20, 1)],
        "2/2": [(25, 50, 1)],
    }

    def run() -> cad_floor_axes.AxisChoice:
        (choice,) = cad_floor_axes.resolve(page, 1, frame, centers, {"1.1": below, "3.1": above})
        return choice

    result = run()
    assert result.selected == 1 and result.centers_norm[1] == (0.3, 0.5)
    above[0]["2", "3/2"] = 7000
    with pytest.raises(ValueError, match="единственного"):
        run()
    above[0]["2", "3/2"] = 3000
    centers["3/2"].append((30.05, 80, 1))
    with pytest.raises(ValueError, match="единственного"):
        run()
    centers["3/2"].pop()
    centers["2/2"].clear()
    with pytest.raises(ValueError, match="ряду"):
        run()


async def test_gap_trial_checks_text_and_leaves_publication_intact(
    db_session: AsyncSession, fake_storage: FakeObjectStorage, monkeypatch: pytest.MonkeyPatch
) -> None:
    await db_session.execute(text("CREATE EXTENSION IF NOT EXISTS postgis"))
    project, revision = await _seed_revision(db_session)
    sheets = [Sheet(revision_id=revision.id, page_index=i) for i in range(9)]
    db_session.add_all(sheets)
    await db_session.flush()
    stamp = "Наименование листа: План плиты +4-го этажа — Корпус 1"
    note = "## Корпус 1\n### Толщины плит:\n- Плита +4го этажа на отм. +12.800 -200мм"
    for i, body in [(0, note), (4, stamp)]:
        block = Region(
            sheet_id=sheets[i].id,
            external_block_id=str(i),
            block_type="text",
            recognition_status="recognized",
            shape_type=RegionShape.RECTANGLE,
            coords_norm=[0, 0, 1, 1],
            raw_content_md=body,
        )
        db_session.add(block)
        if i == 0:
            citation = block
    await db_session.flush()
    bundle = json.loads(_snapshot(floors=[{"floor": 3, "top_mm": 9600, "checked": True}]))
    bundle["slabs"]["views"]["5.1"]["floors"] = [{"floor": 4, "top_mm": 12800, "checked": True}]
    bundle["document"]["sections"] = {
        "1": {"page": 9, "labels": {"12800": [[0.1, 0.2, 0.2, 0.3], [0.6, 0.2, 0.7, 0.3]]}}
    }
    for page in bundle["document"]["pages"]:
        if page["page"] not in (3, 5):
            continue
        region = page["diagnostics"]["region_candidates"][0]
        grid = region["building_axes"]["1"]
        grid["x_pt"] = {"1/1": 10, "2/1": 20, "3/1": 30}
        grid["y_pt"] = {"А/1": 10, "Б/1": 20, "В/1": 30, "Г/1": 40}
        region["line_confirmed_marks"] = [*grid["x_pt"], *grid["y_pt"]]
        if page["page"] == 5:
            page["sheet"]["title"] = "План плиты +4-го этажа — Корпус 1"
            region["marker_warnings"] = ["В/1: повтор марки"]
            details = page["elements"][0]["details"]
            details["scales"] = {"1": 100}
            page["elements"].append(
                {
                    "id": "wall",
                    "element_class": "wall",
                    "polygons_pt": [[[[2, 2], [6, 2], [6, 4], [2, 4], [2, 2]]]],
                    "details": details,
                }
            )
            page["totals"]["wall"] = {"n": 1}
    raw = json.dumps(bundle).encode()
    await publish(db_session, fake_storage, FLAG_ON, project.id, revision.id, raw, None)
    (source,) = (await building(db_session, fake_storage, project)).sources
    args = (db_session, fake_storage, FLAG_ON, project.id, source.job_id)
    rings = {"В/1": [[5, 65, 1], [5, 30, 1]], "А/1": [[5, 10, 1]]}
    proof = {"centers": rings, "openings": {"source": "vector", "confirmed": [1], "edges": []}}
    scan = AsyncMock(return_value=json.dumps(proof).encode())
    monkeypatch.setattr(floor_sections, "scan_pdf", scan)
    original = fake_storage.objects.copy()
    report = await floor_axes.inspect_gaps(*args, [("1", 4)], layers=True, preview=True)
    assert scan.await_args and scan.await_args.kwargs["axis_page"] == 5
    assert report["accepted"] is False and report["trial_floors"] == 2
    trials = report["trials"]
    assert isinstance(trials, list) and trials[0]["openings"]["outside_before_m2"] == 0
    checks = trials[0]["checks"]
    assert isinstance(checks, list) and len(checks) == 1
    assert checks[0]["slab_iou"] == 1 and checks[0]["neighbor"]["floor"] == 3
    citation.raw_content_md = note.replace("200мм", "250мм")
    await db_session.flush()
    with pytest.raises(ValueError, match="записка"):
        await floor_axes.inspect_gaps(*args, [("1", 4)], layers=False)
    assert fake_storage.objects == original
    pub = await floor_sections.active_publication(*args)
    assert [r.floor for r in pub.data.floors] == [3] and "5.1" in pub.data.excluded


async def test_opening_recheck_on_rotated_plan_and_both_neighbors(db_session: AsyncSession) -> None:
    await db_session.execute(text("CREATE EXTENSION IF NOT EXISTS postgis"))
    revision = DocumentRevision(
        id=uuid.uuid4(),
        document_id=uuid.uuid4(),
        source_filename="p.pdf",
        source_mime="application/pdf",
        source_sha256="a" * 64,
    )
    data = assemble(_data(), revision)
    row, hi = data.floors
    hi.view = "9.1"
    original = data.shapes_m[row.view][0]
    data.shapes_m[hi.view] = [[original[0]]]
    wall = [(1.2, -0.7), (1.26, -0.7), (1.26, -1.7), (1.2, -1.7), (1.2, -0.7)]
    data.verticals_m[row.view] = [CadMaskVerticalRead(id="w", kind="wall", polygons_m=[[wall]])]
    frames = {row.view: cad_mask_site.Projection((100, 100), 100, (250, 300))}
    edge = cad_floor_openings.Edge(ring=1, edge=3, dimension=1, position_pt=89.9, support=19)
    proof = cad_floor_openings.Evidence(source="tiles", edges=[edge])
    before = await cad_floor_check.check(db_session, data, frames, "1", 3, 1)
    result, part = await cad_floor_openings.refine(db_session, data, frames, [before], proof, 90)
    assert result.status == "review" and result.changed == [1]
    assert result.delta_m2 == pytest.approx(0.01)
    (opening,) = result.intersections
    assert opening.before_m2 == pytest.approx(0.01) and opening.after_m2 == pytest.approx(0)
    assert opening.boundary_norm[0] == pytest.approx((0.1, 0.1))
    assert part[1][0] == part[1][-1] and part[1][0][0] == pytest.approx(1.26)
    assert original[1][0][0] == 1.25
    # Нижний сосед точно совпадал. Выход уменьшился, но потеря IoU блокирует всю правку.
    lo = row.model_copy(update={"floor": 2, "view": "10.1", "top_mm": 6400})
    data.floors.insert(0, lo)
    data.shapes_m[lo.view] = [original]
    below = await cad_floor_check.check(db_session, data, frames, "1", 3, -1)
    refused, part = await cad_floor_openings.refine(
        db_session, data, frames, [before, below], proof, 90
    )
    assert refused.status == "rejected" and part == original and refused.delta_m2 == 0
    assert refused.iou_after["10.1"] < 1
    edge.position_pt = 85
    with pytest.raises(ValueError, match="2 pt"):
        await cad_floor_openings.refine(db_session, data, frames, [before], proof, 90)


def test_zones_require_common_bottom_and_one_recognized_section() -> None:
    scan = cad_floor_zones.Scan(
        tops_mm=(10200, 10300),
        thickness_mm=(200, 300),
        detail="4.3",
        ring_pt=[(0, 0), (1, 1), (2, 0), (0, 0)],
        labels_norm=[(0.5, 0.5)] * 4,
        local_labels=[],
    )
    quote = "Сечение 4.3-4.3 с отметками +10.300, +10.200 и +10.000."
    assert cad_floor_zones._quotes(quote + " Сечение 4.4: +11.200.", scan) == [quote]
    assert not cad_floor_zones._quotes(quote.replace("4.3-4.3", "4.3-4.4"), scan)
    assert not cad_floor_zones._quotes("Сечение 4.5: +10.300; " + quote, scan)
    assert not cad_floor_zones._quotes(
        quote.replace("4.3-", "4.30-").replace("-4.3 ", "-4.30 "), scan
    )
    with pytest.raises(ValueError, match="противоречит"):
        cad_floor_zones._quotes(quote.replace("10.000", "10.050"), scan)
    with pytest.raises(ValueError, match="низа"):
        scan.model_copy(update={"thickness_mm": (220, 300)}).bottom()


async def test_zone_split_preserves_holes_and_detached_parts(db_session: AsyncSession) -> None:
    await db_session.execute(text("CREATE EXTENSION IF NOT EXISTS postgis"))
    shell = [[0, 0], [10, 0], [10, 10], [0, 10], [0, 0]]
    hole = [[2, 2], [4, 2], [4, 4], [2, 4], [2, 2]]
    slab = {"type": "Polygon", "coordinates": [shell, hole]}
    shapes = json.dumps([{"kind": k, "geom": slab} for k in ("slab", "next_slab")])
    strip = [[6, 0], [7, 0], [7, 10], [6, 10], [6, 0]]
    ring = json.dumps({"type": "Polygon", "coordinates": [strip]})
    row = (await db_session.execute(cad_floor_zones._SPLIT, {"shapes": shapes, "ring": ring})).one()
    assert row.low_area == 10 and row.high_area == 86 and row.total == 96
    assert row.detached_area == 30 and len(json.loads(row.high_geo)["coordinates"]) == 2
    inside_void = json.dumps({"type": "Polygon", "coordinates": [hole]})
    result = await db_session.execute(
        cad_floor_zones._SPLIT, {"shapes": shapes, "ring": inside_void}
    )
    assert result.one_or_none() is None
