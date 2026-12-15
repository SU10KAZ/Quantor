import hashlib
import json
import uuid
from collections.abc import Callable
from dataclasses import replace
from unittest.mock import AsyncMock

import pytest
from httpx import AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.context import CredentialKind
from app.cad_worker import floor_sections
from app.contracts.cad_floor_check import CadFloorCheckRead
from app.contracts.cad_monolith import MonolithPagesFile, MonolithSectionFile
from app.contracts.cad_slab_preview import CadBaseSlabRead, CadMaskVerticalRead
from app.domain import RegionShape, Role
from app.models import DocumentRevision, Region, Sheet, Workspace
from app.services import cad_floor_text, cad_floor_trial
from app.services.cad_floor_check import check, section_check
from app.services.cad_mask_import import publish
from app.services.cad_mask_site import Projection, project_floors
from app.services.cad_slab_preview import assemble
from tests.conftest import FakeObjectStorage, make_context
from tests.test_cad_mask_site import _page
from tests.test_cad_monolith_api import FLAG_OFF, FLAG_ON, _seed_revision
from tests.test_cad_slab_preview import _data, _snapshot


async def test_control_access_and_repeated_view(
    db_session: AsyncSession,
    fake_storage: FakeObjectStorage,
    build_api: Callable[..., AsyncClient],
    second_workspace: Workspace,
) -> None:
    await db_session.execute(text("CREATE EXTENSION IF NOT EXISTS postgis"))
    project, revision = await _seed_revision(db_session)
    db_session.add_all([Sheet(revision_id=revision.id, page_index=i) for i in range(9)])
    await db_session.flush()
    await publish(db_session, fake_storage, FLAG_ON, project.id, revision.id, _snapshot(), None)
    base = f"/api/v1/projects/{project.id}/cad/building3d/masks"
    async with build_api(make_context(), settings=FLAG_ON) as client:
        building = (await client.get(base)).json()
        sha = building["preview"]["inputs_sha256"]
        job_id = building["sources"][0]["job_id"]
        url = (
            f"{base}/control?revision_id={revision.id}&inputs_sha256={sha}"
            f"&publication_id={job_id}&grid=1&floor=3&direction=above"
        )
        response = await client.get(url)
        assert response.status_code == 200
        data = response.json()
        assert not data["accepted"] and data["comparison"] == "repeated_view"
        assert data["slab_iou"] is None and data["outside_count"] is None
        assert data["slab_outer_delta_m2"] is None and data["slab_holes_delta_m2"] is None
        assert (await client.get(url + "&trial=true")).json()["trial"]["status"] == "shared_view"
        (layer,) = data["layers"]
        assert layer["area_m2"] == pytest.approx(11)
        shell, hole = layer["polygons_norm"][0]
        assert [0.4, 0.3] in shell and [0.1, 0.1] in hole
        assert (await client.get(url.replace(sha, "0" * 64))).status_code == 409
        assert (await client.get(url.replace(job_id, str(uuid.uuid4())))).status_code == 409
        assert (await client.get(url.replace("floor=3", "floor=1"))).status_code == 409
    async with build_api(make_context(), settings=FLAG_OFF) as client:
        assert (await client.get(url)).status_code == 403
    foreign = make_context(platform_admin=False, workspace_id=second_workspace.id)
    async with build_api(foreign, settings=FLAG_ON) as client:
        assert (await client.get(url)).status_code == 404


async def test_legacy_sections_and_excluded_plan(
    db_session: AsyncSession,
    fake_storage: FakeObjectStorage,
    build_api: Callable[..., AsyncClient],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await db_session.execute(text("CREATE EXTENSION IF NOT EXISTS postgis"))
    project, revision = await _seed_revision(db_session)
    db_session.add_all([Sheet(revision_id=revision.id, page_index=i) for i in range(9)])
    await db_session.flush()
    bundle = json.loads(
        _snapshot(floors=[{"floor": i, "top_mm": i * 3200, "checked": True} for i in (3, 5)])
    )
    bundle["slabs"]["views"]["5.1"]["floors"] = [{"floor": 4, "top_mm": 12800, "checked": True}]
    for page in bundle["document"]["pages"]:
        if page["page"] == 5:
            page["sheet"]["title"] = "План плиты +4-го этажа — Корпус 1"
        if page["page"] in (3, 5):
            region = page["diagnostics"]["region_candidates"][0]
            grid = region["building_axes"]["1"]
            grid["x_pt"] = {"1": 10, "2": 20, "3": 30}
            grid["y_pt"] = {"А": 10, "Б": 20, "В": 30, "Г": 40}
            region["line_confirmed_marks"] = [*grid["x_pt"], *grid["y_pt"]]
            if page["page"] == 5:
                region["marker_warnings"] = ["В: повтор марки"]
                grid["y_pt"]["В"] = 89
    await publish(
        db_session,
        fake_storage,
        FLAG_ON,
        project.id,
        revision.id,
        json.dumps(bundle).encode(),
        None,
    )
    base = f"/api/v1/projects/{project.id}/cad/building3d/masks"
    async with build_api(make_context(), settings=FLAG_ON) as client:
        building = (await client.get(base)).json()
        job = uuid.UUID(building["sources"][0]["job_id"])
        url = (
            f"{base}/control?revision_id={revision.id}&inputs_sha256={building['preview']['inputs_sha256']}"
            f"&publication_id={job}&grid=1&floor=3&direction=above"
        )
        initial = (await client.get(url)).json()
        assert initial["section"] is None and initial["gaps"][0]["section_top_mm"] is None
        section = MonolithSectionFile(
            page=9,
            labels={
                z: [(0.1, y, 0.2, y + 0.01), (0.7, y, 0.8, y + 0.01)]
                for z, y in ((9600, 0.8), (12800, 0.5), (16000, 0.2))
            },
        )
        scan = AsyncMock(return_value={"1": section})
        monkeypatch.setattr(floor_sections, "_scan", scan)
        original = fake_storage.objects.copy()
        args = (db_session, fake_storage, FLAG_ON, project.id, job)
        dry = await floor_sections.enrich(*args, dry_run=True)
        assert original == fake_storage.objects
        assert await floor_sections.enrich(*args, dry_run=False) == dry
        assert await floor_sections.enrich(*args, dry_run=False) == dry
        assert scan.await_count == 2
        (key,) = fake_storage.objects.keys() - original.keys()
        assert all(fake_storage.objects[k] == v for k, v in original.items())
        report = CadFloorCheckRead.model_validate((await client.get(url)).json())
        assert report.section and report.section.status == "source"
        assert not report.neighbor and report.slab_iou is None
        (gap,) = report.gaps
        assert gap.floor == 4 and gap.plan_page == 5 and gap.thickness_mm == [200]
        assert gap.section_top_mm == gap.plan_top_mm == 12800 and len(gap.labels_norm) == 2
        assert "В: повтор марки" in gap.reasons
        # Этажи 3 и 5 опираются на один вид; это одна сверка.
        assert [(a.floor, a.common_axes, a.residual_mm) for a in gap.axes] == [(3, (3, 3), 0)]
        fake_storage.objects[key] += b" "
        assert (await client.get(url)).status_code == 409
        for field in ("masks", "pdf"):
            raw = dry.model_copy(update={field: "0" * 64}).model_dump_json().encode()
            fake_storage.objects[key] = raw
            fake_storage.metadata[key]["sha256"] = hashlib.sha256(raw).hexdigest()
            assert (await client.get(url)).status_code == 409


async def test_check_holes_overlap_missing_floor_and_invalid_shape(
    db_session: AsyncSession,
) -> None:
    await db_session.execute(text("CREATE EXTENSION IF NOT EXISTS postgis"))
    revision = DocumentRevision(
        id=uuid.uuid4(),
        document_id=uuid.uuid4(),
        source_filename="p.pdf",
        source_mime="application/pdf",
        source_sha256="a" * 64,
    )
    data = assemble(_data(), revision)
    a, b = data.floors
    b.view = "9.1"
    slab = data.shapes_m[a.view][0]
    data.shapes_m[b.view] = [[slab[0]]]
    # Верхнее сечение без отверстия. Два наложенных элемента нижнего
    # занимают одно и то же отверстие: два замечания, но одна площадь.
    item = CadMaskVerticalRead(id="v", kind="wall", polygons_m=[[slab[1]]])
    data.verticals_m[a.view] = [
        item,
        item.model_copy(update={"id": "v2", "polygons_m": [[slab[1][::-1]]]}),
    ]
    data.verticals_m[b.view] = [item]
    frames = {a.view: Projection((100, 100), 100, (250, 300))}

    async def run() -> CadFloorCheckRead:
        return await check(db_session, data, frames, a.grid, a.floor, 1)

    result = await run()
    assert result.slab_iou == pytest.approx(11 / 12)
    assert result.vertical_iou == pytest.approx(1)
    assert result.outside_count == 2
    areas = {layer.kind: layer.area_m2 for layer in result.layers}
    assert areas["outside"] == pytest.approx(1)
    assert areas["duplicate"] == pytest.approx(1)
    assert areas["slab_delta"] == pytest.approx(1)
    assert result.slab_outer_delta_m2 == 0 and result.slab_holes_delta_m2 == pytest.approx(1)
    assert areas["only_here"] == areas["only_there"] == 0
    # Дополнительная часть снаружи, остров внутри отверстия уже покрыт верхней плитой.
    data.shapes_m[b.view].append([[(5, 0), (6, 0), (6, 2), (5, 2), (5, 0)]])
    data.shapes_m[a.view].append([[(1.5, -1), (2, -1), (2, -1.5), (1.5, -1.5), (1.5, -1)]])
    mixed = await run()
    assert mixed.slab_outer_delta_m2 == pytest.approx(2)
    assert mixed.slab_holes_delta_m2 == pytest.approx(0.75)
    data.verticals_m[b.view] = []
    missing = await run()
    assert missing.vertical_iou is None
    assert "only_here" not in {layer.kind for layer in missing.layers}
    moved = item.model_copy(update={"polygons_m": [[[(-1, 0), (0, 0), (0, 1), (-1, 1), (-1, 0)]]]})
    data.verticals_m[b.view] = [moved]
    changed = await run()
    assert changed.vertical_iou == 0
    extra = next(layer for layer in changed.layers if layer.kind == "only_there")
    assert extra.clipped and extra.area_m2 == 1 and not extra.polygons_norm
    b.floor += 1
    assert (await run()).comparison == "no_neighbor"
    b.floor -= 1
    b.grid = "2"
    assert (await run()).neighbor is None
    item.polygons_m = [[[(0, 0), (1, 1), (0, 1), (1, 0), (0, 0)]]]
    with pytest.raises(ValueError, match="геометрия"):
        await run()


async def test_auto_check_rotated_sheet_uses_its_own_frame(db_session: AsyncSession) -> None:
    await db_session.execute(text("CREATE EXTENSION IF NOT EXISTS postgis"))
    revision = DocumentRevision(
        id=uuid.uuid4(), document_id=uuid.uuid4(), source_filename="p.pdf", source_sha256="b" * 64
    )
    doc = MonolithPagesFile.model_validate(
        {"generator_version": "test", "pages": [_page(2, 0, 10), _page(3, 90, 30)]}
    )
    rows = [
        CadBaseSlabRead(
            page=i,
            view=f"{i}.1",
            level_source="plan",
            grid="2",
            floor=i,
            top_mm=3300 * i,
            thickness_mm=200,
            holes=0,
            area_m2=1,
            volume_m3=0.2,
        )
        for i in [2, 3]
    ]
    frames: dict[str, Projection] = {}
    preview = project_floors(doc, revision, "c" * 64, rows, {}, frames)
    assert preview
    result = await check(db_session, preview, frames, "2", 3, -1)
    assert result.common_axes == (3, 3) and result.residual_mm == 0
    assert result.slab_iou == pytest.approx(1)
    slab = next(layer for layer in result.layers if layer.kind == "slab")
    assert (0.3, 0.1) in slab.polygons_norm[0][0]
    assert (0.4, 0.2) in slab.polygons_norm[0][0]


def test_paired_section_mismatch_bracketed_and_ambiguous() -> None:
    revision = DocumentRevision(
        id=uuid.uuid4(),
        document_id=uuid.uuid4(),
        source_filename="p.pdf",
        source_mime="application/pdf",
        source_sha256="a" * 64,
    )
    row, hi = assemble(_data(), revision).floors
    row.section_page = None
    lo = row.model_copy(update={"floor": 2, "top_mm": 6400})
    levels = {r.floor: r for r in (lo, row, hi)}
    section = MonolithSectionFile(
        page=9,
        labels={
            z: [(0.1, y, 0.2, y + 0.01), (0.7, y, 0.8, y + 0.01)]
            for z, y in ((6400, 0.8), (9700, 0.5), (12800, 0.2))
        },
    )
    result = section_check(section, levels, row, hi)
    assert result and result.status == "mismatch" and result.delta_mm == 100
    assert result.interval_mm == 3100
    section.labels[9800] = [(0.1, 0.4, 0.2, 0.41)]
    result = section_check(section, levels, row, hi)
    assert result and result.status == "unresolved" and not result.labels_norm
    section.labels[9600] = section.labels.pop(9700)
    result = section_check(section, levels, row, hi)
    assert result and result.status == "paired"
    row.section_page = 9
    result = section_check(section, levels, row, hi)
    assert result and result.status == "source"


async def test_trial_rejects_worse_opposite_neighbor(db_session: AsyncSession) -> None:
    await db_session.execute(text("CREATE EXTENSION IF NOT EXISTS postgis"))
    revision = DocumentRevision(
        id=uuid.uuid4(),
        document_id=uuid.uuid4(),
        source_filename="p.pdf",
        source_mime="application/pdf",
        source_sha256="a" * 64,
    )
    data = assemble(_data(), revision)
    a, b = data.floors
    b.view = "9.1"
    data.shapes_m[b.view] = data.shapes_m[a.view]
    points = [(0.25, 0.1), (1.2, 0.1), (1.2, 0.3001), (0.25, 0.3001), (0.25, 0.1)]
    item = CadMaskVerticalRead(id="v", kind="wall", polygons_m=[[points]])
    data.verticals_m = {a.view: [item], b.view: [item]}
    frames = {a.view: Projection((100, 100), 100, (250, 300))}
    report = await check(db_session, data, frames, a.grid, a.floor, -1)
    trial = await cad_floor_trial.simulate(db_session, data, frames, report, -1, uuid.uuid4())
    assert trial.status == "rejected" and trial.trimmed_ids == ["v"]
    assert trial.opposite_iou_before == 1 and not trial.layers
    assert item.polygons_m[0][0][2][1] == 0.3001


async def test_text_provenance_mcp_and_session_review(
    db_session: AsyncSession,
    fake_storage: FakeObjectStorage,
    build_api: Callable[..., AsyncClient],
) -> None:
    from app.services import mcp_server

    await db_session.execute(text("CREATE EXTENSION IF NOT EXISTS postgis"))
    project, revision = await _seed_revision(db_session)
    sheets = [Sheet(revision_id=revision.id, page_index=i) for i in range(9)]
    db_session.add_all(sheets)
    await db_session.flush()
    stamp = "> Наименование листа: План плиты +3-го этажа — Корпус 1 | Штамп"
    table = "| Этаж | Отм. верха плиты |\n|---|---|\n| Этаж 03 | +9,600 |"
    note = (
        "## Корпус 1\n### Толщины плит перекрытий:\n"
        "- Плиты с +2го по +5й этаж -220мм\n"
        "с локальными утолщениями (капителями) толщиной 500мм\n"
        "- Плита в уровне +3го этажа на отм. +9.600 -200мм\n"
        "- Плита в уровне +4го этажа на отм. +12.800 -250мм\n"
        "## Корпус 2\n### Толщины плит:\n- Плита +3го этажа -400мм"
    )
    for i, (idx, body) in enumerate([(2, stamp + "\n" + table), (2, stamp), (0, note)]):
        db_session.add(
            Region(
                sheet_id=sheets[idx].id,
                external_block_id=str(i),
                block_type="text",
                recognition_status="recognized",
                shape_type=RegionShape.RECTANGLE,
                coords_norm=[0, 0, 1, 1],
                raw_content_md=body,
            )
        )
    await db_session.flush()
    raw = json.loads(_snapshot(floors=[{"floor": 3, "top_mm": 9600, "checked": True}]))
    page = raw["document"]["pages"][0]
    for name in ("wall1", "wall2"):
        page["elements"].append(
            {
                "id": name,
                "element_class": "wall",
                "polygons_pt": [[[[1, 1], [9, 1], [9, 9], [1, 9], [1, 1]]]],
                "details": page["elements"][0]["details"],
            }
        )
    page["totals"]["wall"] = {"n": 2}
    await publish(
        db_session, fake_storage, FLAG_ON, project.id, revision.id, json.dumps(raw).encode(), None
    )
    base = f"/api/v1/projects/{project.id}/cad/building3d/masks"
    async with build_api(make_context(), settings=FLAG_ON) as client:
        caller = mcp_server.Caller(client)
        summary = (
            await mcp_server.list_cad_floor_checks(caller, {"project": str(project.id)})
        ).data
        query = {k: summary[k] for k in ("revision_id", "publication_id", "inputs_sha256")}
        query.update(grid="1", floor=3, direction="above")
        params = {**query, "trial": True}
        info = (
            await mcp_server.inspect_cad_floor(caller, {"project": str(project.id), **params})
        ).data
        assert "polygons_norm" not in str(info) and "quote" not in str(info)
        response = await client.get(base + "/control", params=params)
        report = CadFloorCheckRead.model_validate(response.json())
        assert [(e.kind, e.status) for e in report.evidence] == [
            ("title", "match"),
            ("level_table", "match"),
            ("slab_note", "context"),
            ("slab_note", "match"),
        ]
        assert report.evidence[-1].thickness_mm == 200 and report.evidence[-1].page == 1
        gap = await cad_floor_text.read(db_session, revision.id, report.current, {4})
        assert gap[-1].kind == "gap" and gap[-1].top_mm == 12800
        trial = report.trial
        assert trial and trial.status == "review" and trial.removed_ids == ["wall2"]
        assert report.vertical_count == 2 and not report.accepted
        url = base + "/control/review"
        body = {
            **query,
            "previous_version": 0,
            "comment": "Проверено",
            "approved": True,
            "candidate_sha256": trial.candidate_sha256,
        }
        assert (
            await client.post(url, json={**body, "candidate_sha256": "0" * 64})
        ).status_code == 409
        saved = await client.post(url, json=body)
        assert saved.status_code == 200 and saved.json()["version"] == 1
        assert (await client.post(url, json=body)).status_code == 409
        next_report = (await client.get(base + "/control", params=params)).json()
        assert next_report["trial"]["decision"]["approved"] and not next_report["accepted"]
        assert next_report["vertical_count"] == 2
        conflict = cad_floor_text.extract(
            [(3, uuid.uuid4(), "text", stamp + "\n" + table.replace("600", "700"))],
            report.current,
            None,
        )
        assert conflict[0].status == "conflict"
        report.evidence = conflict
        blocked = await cad_floor_trial.simulate(
            db_session, assemble(_data(), revision), {}, report, 1, uuid.uuid4()
        )
        assert blocked.status == "conflict" and not blocked.candidate_sha256
        other = stamp.replace("Корпус 1", "Корпус 2")
        ambiguous = cad_floor_text.extract(
            [(3, uuid.uuid4(), "text", "\n".join((stamp, other, table)))], report.current, None
        )
        assert [(e.kind, e.status) for e in ambiguous] == [("title", "context")] * 2
        misleading = (
            stamp + "\n## Условные обозначения\n" + table + "\n## Page 4\n" + other + "\n" + note
        )
        unrelated = cad_floor_text.extract(
            [
                (3, uuid.uuid4(), "text", misleading),
                (
                    1,
                    uuid.uuid4(),
                    "text",
                    "## Корпус 1\n### Толщины плит:\nПлита +3го этажа с капителями толщиной 500мм",
                ),
            ],
            report.current,
            None,
        )
        assert [(e.kind, e.status) for e in unrelated] == [("title", "match")]
    for ctx in (
        replace(make_context(), credential=CredentialKind.API_TOKEN),
        make_context(Role.VIEWER),
    ):
        async with build_api(ctx, settings=FLAG_ON) as client:
            assert (await client.post(url, json=body)).status_code == 403
