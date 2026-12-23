"""Перепроверка марки по маскам, включая публикации без групп и неполные owners."""

import hashlib
from collections.abc import AsyncIterator
from unittest.mock import MagicMock
from uuid import UUID

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.cad_monolith import (
    MonolithDepthGroup,
    MonolithElementFile,
    MonolithLineRow,
    MonolithPageFile,
    MonolithPagesFile,
)
from app.domain import JobStatus, JobType
from app.models import Job
from app.services import cad as cad_service
from app.services import cad_monolith
from app.services.cad_monolith_estimates import _line_columns, plan_rows
from app.services.cad_monolith_regions import check_plan_masks
from app.storage.base import ObjectNotFoundError, ObjectStat, ObjectStorage, StoredObject
from tests.test_cad_fresh_masks import _document, _fresh


def _ring(x: float, y: float, right: float, bottom: float) -> list[list[float]]:
    return [[x, y], [right, y], [right, bottom], [x, bottom], [x, y]]


def _page(rotation: int, grouped: bool) -> MonolithPageFile:
    page = _fresh(1, 3, 1)
    diag = page.diagnostics
    diag.rotation = rotation
    diag.region_candidates[0].bounds_norm = [0, 0, 1, 1]
    if rotation == 90:
        diag.page_size_pt = [120, 140]
    ev = diag.plan_evidence
    assert ev
    if grouped:
        ev.labels_pt.append((80, 80, 100, 90))
        for i, bounds in enumerate(ev.labels_pt):
            mark = {"top_mm": 9000, "bounds_pt": [58 + 20 * i, 68, 82 + 20 * i, 78]}
            ev.depth_groups.append(
                MonolithDepthGroup.model_validate(
                    {
                        "bounds_pt": bounds,
                        "thickness_mm": 200,
                        "owners": ["slab"],
                        "rows": [{**mark, "labels": []}],
                        "nearby": [mark],
                    }
                )
            )
        ev.line_rows = []
    return page


@pytest.mark.parametrize("rotation", [0, 90])
@pytest.mark.parametrize("grouped", [False, True])
@pytest.mark.parametrize(
    ("position", "accepted"),
    [
        ("outside", True),
        ("edge", False),
        ("vertex", False),
        ("inside", False),
        ("hole", True),
        ("hole_edge", False),
    ],
)
def test_stairs_override_missing_owner(
    rotation: int, grouped: bool, position: str, accepted: bool
) -> None:
    page = _page(rotation, grouped)
    center = 90 if grouped else 70
    x, y = (85, 120 - center) if rotation else (center, 85)
    left = {"outside": 1, "edge": 0, "vertex": 0}.get(position, -6)
    part = [_ring(x + left, y if position == "vertex" else y - 6, x + 6, y + 6)]
    if position in ("hole", "hole_edge"):
        part.append(_ring(x if position == "hole_edge" else x - 2, y - 2, x + 2, y + 2))
    page.elements.append(
        MonolithElementFile(
            id="stairs",
            element_class="stairs",
            polygons_pt=[[_ring(12, 12, 15, 15)], part],
            details={"roi": 1},
        )
    )
    assert check_plan_masks(page, None)[0]
    rows, skipped, review = plan_rows(_document(page), {1})
    assert not review
    if accepted:
        assert not skipped
        assert [(r.floor, r.top_mm, r.thickness_mm) for r in rows] == [(3, 9000, 200)]
    else:
        assert not rows
        assert skipped == {"1": "Не подтверждены строки этажей и отметок линейного плана"}


@pytest.mark.parametrize("kind", ["slab_hole", "review", "zone", "unresolved_zone", "vertical"])
def test_line_columns_check_only_depth_competitors(kind: str) -> None:
    page = _page(0, True)
    ev = page.diagnostics.plan_evidence
    assert ev
    page.elements.append(
        MonolithElementFile(id="other", element_class=kind, polygons_pt=[[_ring(90, 80, 95, 90)]])
    )
    assert _line_columns(page, page.elements[0], ev, [9000]) is (kind == "vertical")


@pytest.mark.parametrize("position", ["edge", "hole", "hole_edge"])
def test_slab_requires_strict_interior(position: str) -> None:
    page = _page(0, True)
    ev = page.diagnostics.plan_evidence
    assert ev
    slab = page.elements[0]
    rings = slab.polygons_pt[0]
    if position == "edge":
        rings[0] = _ring(10, 10, 90, 100)
    else:
        rings.append(_ring(90 if position == "hole_edge" else 85, 80, 95, 90))
    assert not _line_columns(page, slab, ev, [9000])


@pytest.mark.parametrize("rotation", [0, 90])
@pytest.mark.parametrize("shared", [False, True])
def test_old_columns_need_distinct_floor_captions(rotation: int, shared: bool) -> None:
    page = _page(rotation, True)
    ev = page.diagnostics.plan_evidence
    assert ev
    for i, group in enumerate(ev.depth_groups):
        end = 58 if shared else 57 + 20 * i
        group.rows[0].labels = [(3, (end - 8, 68, end, 78))]
    assert check_plan_masks(page, None)[0]
    rows, skipped, _ = plan_rows(_document(page), {1})
    assert bool(skipped) is shared
    assert [r.top_mm for r in rows] == ([] if shared else [9000])


@pytest.mark.parametrize(
    "case", ["different", "same", "missing", "ambiguous", "duplicate", "other", "shared"]
)
def test_floor_disagreement_is_a_note_not_a_height(case: str) -> None:
    page = _page(0, True)
    ev = page.diagnostics.plan_evidence
    assert ev
    ev.conflict = True
    ev.floors = [3, 4]
    ev.thickness_mm = [200, 250]
    for i, group in enumerate(ev.depth_groups):
        x = i * 20
        group.owners = [f"r{i + 1}"]
        group.thickness_mm = ev.thickness_mm[i]
        group.rows[0].labels = [(3, (40 + x, 68, 56 + x, 78))]
        row = MonolithLineRow(
            top_mm=12000 if i == 0 or case == "same" else 12100,
            bounds_pt=(58 + x, 56, 82 + x, 66),
            labels=[(4, (40 + x, 56, 56 + x, 66))],
        )
        if i and case in {"other", "ambiguous"}:
            row.labels.append((5, (40 + x, 56, 56 + x, 66)))
            if case == "other":
                row.labels.pop(0)
        if i and case == "missing":
            row.labels.clear()
        if i and case == "duplicate":
            group.rows.append(row.model_copy())
        if case == "shared":
            row.labels = [(4, (40, 56, 58, 66))]
        group.rows.append(row)
    original = ev.model_dump()
    _, notes = check_plan_masks(page, None)
    if case == "shared":
        assert any("Одна подпись этажа" in note for note in notes)
    alerts = [note for note in notes if "разные отметки" in note]
    if case == "different":
        (alert,) = alerts
        assert "4 этаж" in alert and "200 мм / +12,000" in alert and "250 мм / +12,100" in alert
    else:
        assert not alerts
    assert ev.model_dump() == original
    assert not plan_rows(_document(page), {1})[0]


@pytest.mark.asyncio
@pytest.mark.parametrize("rotation", [0, 90])
async def test_read_sheet_masks_exposes_depth_groups_without_changing_mask_sha(
    rotation: int,
) -> None:
    page = _page(rotation, True)
    ev = page.diagnostics.plan_evidence
    assert ev
    ev.conflict = True
    ev.floors = [3, 4]
    ev.thickness_mm = [200, 250]
    for i, group in enumerate(ev.depth_groups):
        group.thickness_mm = ev.thickness_mm[i]
        group.rows[0].labels = [(3, (12 + 20 * i, 68, 28 + 20 * i, 78))]
        group.rows.append(
            MonolithLineRow(
                top_mm=12000 + 100 * i,
                bounds_pt=(58 + 20 * i, 56, 82 + 20 * i, 66),
                labels=[(4, (12 + 20 * i, 56, 28 + 20 * i, 66))],
            )
        )

    doc = MonolithPagesFile(generator_version="synthetic", pages=[page])
    doc_bytes = doc.model_dump_json(by_alias=True).encode()
    doc_sha = hashlib.sha256(doc_bytes).hexdigest()

    objects: dict[str, bytes] = {}

    async def put(key: str, data: bytes, **kwargs: object) -> StoredObject:
        objects[key] = data
        return StoredObject(key, len(data), hashlib.sha256(data).hexdigest())

    async def stream(key: str) -> AsyncIterator[bytes]:
        yield objects[key]

    def stat(key: str) -> ObjectStat:
        if key not in objects:
            raise ObjectNotFoundError(key)
        return ObjectStat(key, len(objects[key]), None, None, {})

    storage = MagicMock(spec=ObjectStorage)
    storage.put_bytes.side_effect = put
    storage.iter_stream.side_effect = stream
    storage.stat.side_effect = stat

    workspace, project_id, revision, job_id = (UUID(int=i) for i in range(1, 5))
    artifact_key = cad_service.artifact_storage_key(
        revision, job_id, 1, cad_monolith.MONOLITH_PAGES_JSON
    )
    objects[artifact_key] = doc_bytes

    session = MagicMock(spec=AsyncSession)
    session.scalars.return_value = MagicMock()
    session.scalars.return_value.one_or_none.return_value = None

    count, hashes = await cad_monolith.publish_pages(
        session,
        storage,
        workspace_id=workspace,
        project_id=project_id,
        revision_id=revision,
        job_id=job_id,
        attempt=1,
        document=doc,
    )
    assert count == 1
    sheet = session.add.call_args_list[0].args[0]
    mask_key = cad_monolith.masks_storage_key(workspace, project_id, revision, job_id, 1, 1)
    assert sheet.polygons_storage_key == mask_key
    assert hashlib.sha256(objects[mask_key]).hexdigest() == hashes[1]
    assert b"depth_groups" not in objects[mask_key]

    publication = Job(
        id=job_id,
        workspace_id=workspace,
        project_id=project_id,
        job_type=JobType.CAD_MONOLITH,
        status=JobStatus.SUCCEEDED,
        attempt=1,
        payload={
            "revision_id": str(revision),
            "stage_mode": "auto_masks",
            "cad_result": {
                "attempt": 1,
                "processed_pages": [1],
                "polygons_sha256": {"1": hashes[1]},
                "artifacts": [
                    {
                        "name": cad_monolith.MONOLITH_PAGES_JSON,
                        "key": artifact_key,
                        "sha256": doc_sha,
                    }
                ],
            },
        },
    )

    session.scalars.return_value.one_or_none.side_effect = [sheet, publication]
    read = await cad_monolith.read_sheet_masks(
        session,
        storage,
        workspace_id=workspace,
        project_id=project_id,
        revision_id=revision,
        page_index=1,
    )
    assert read.depth_conflict is True
    assert [g.thickness_mm for g in read.depth_groups] == [200, 250]
    assert [r.top_mm for r in read.depth_groups[1].rows] == [9000, 12100]
    assert hashlib.sha256(objects[mask_key]).hexdigest() == hashes[1]

    # Несовпадение SHA артефакта не ломает чтение маски, но не отдаёт depth_groups.
    publication.payload["cad_result"]["artifacts"][0]["sha256"] = "0" * 64
    session.scalars.return_value.one_or_none.side_effect = [sheet, publication]
    bad_sha = await cad_monolith.read_sheet_masks(
        session,
        storage,
        workspace_id=workspace,
        project_id=project_id,
        revision_id=revision,
        page_index=1,
    )
    assert bad_sha.depth_groups == [] and bad_sha.depth_conflict is None

    # Выход рамки за габариты страницы отклоняет группы.
    broken_page = page.model_copy(deep=True)
    assert broken_page.diagnostics.plan_evidence is not None
    broken_page.diagnostics.plan_evidence.depth_groups[0].rows[0].bounds_pt = (-1, 0, 10, 10)
    broken_bytes = (
        MonolithPagesFile(generator_version="synthetic", pages=[broken_page])
        .model_dump_json(by_alias=True)
        .encode()
    )
    objects[artifact_key] = broken_bytes
    publication.payload["cad_result"]["artifacts"][0]["sha256"] = hashlib.sha256(
        broken_bytes
    ).hexdigest()
    session.scalars.return_value.one_or_none.side_effect = [sheet, publication]
    out_of_bounds = await cad_monolith.read_sheet_masks(
        session,
        storage,
        workspace_id=workspace,
        project_id=project_id,
        revision_id=revision,
        page_index=1,
    )
    assert out_of_bounds.depth_groups == [] and out_of_bounds.depth_conflict is None

    # Смена поворота в артефакте или отсутствие plan_evidence отклоняют группы.
    wrong_rot = page.model_copy(deep=True)
    wrong_rot.diagnostics.rotation = 90 if rotation == 0 else 0
    wrong_rot_bytes = (
        MonolithPagesFile(generator_version="synthetic", pages=[wrong_rot])
        .model_dump_json(by_alias=True)
        .encode()
    )
    objects[artifact_key] = wrong_rot_bytes
    publication.payload["cad_result"]["artifacts"][0]["sha256"] = hashlib.sha256(
        wrong_rot_bytes
    ).hexdigest()
    session.scalars.return_value.one_or_none.side_effect = [sheet, publication]
    rot_mismatch = await cad_monolith.read_sheet_masks(
        session,
        storage,
        workspace_id=workspace,
        project_id=project_id,
        revision_id=revision,
        page_index=1,
    )
    assert rot_mismatch.depth_groups == [] and rot_mismatch.depth_conflict is None

    no_ev = page.model_copy(deep=True)
    no_ev.diagnostics.plan_evidence = None
    no_ev_bytes = (
        MonolithPagesFile(generator_version="synthetic", pages=[no_ev])
        .model_dump_json(by_alias=True)
        .encode()
    )
    objects[artifact_key] = no_ev_bytes
    publication.payload["cad_result"]["artifacts"][0]["sha256"] = hashlib.sha256(
        no_ev_bytes
    ).hexdigest()
    session.scalars.return_value.one_or_none.side_effect = [sheet, publication]
    missing_ev = await cad_monolith.read_sheet_masks(
        session,
        storage,
        workspace_id=workspace,
        project_id=project_id,
        revision_id=revision,
        page_index=1,
    )
    assert missing_ev.depth_groups == [] and missing_ev.depth_conflict is None
