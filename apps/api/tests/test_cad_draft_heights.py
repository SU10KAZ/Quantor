"""Правки уровня живут отдельно от масок и повторяющихся планов."""

import hashlib
import uuid
from collections.abc import Callable

from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.cad_draft_heights import CadDraftHeightEvidence
from app.contracts.cad_slab_preview import CadSiteDraftRead
from app.domain import Role
from app.models import CadDraftHeight, Sheet, Workspace
from app.services import cad_draft_heights, cad_mask_import, cad_site_drafts
from tests.conftest import FakeObjectStorage, make_context
from tests.test_cad_monolith_api import FLAG_OFF, FLAG_ON, _seed_revision
from tests.test_cad_slab_preview import _snapshot


def _scene(job: uuid.UUID, revision: uuid.UUID, sha: str) -> CadSiteDraftRead:
    ring = [[0, 0], [1, 0], [0, 1], [0, 0]]
    return CadSiteDraftRead.model_validate(
        {
            "key": "test",
            "title": "Секция",
            "isolated": False,
            "site": {
                "job_id": job,
                "revision_id": revision,
                "masks_sha256": sha,
                "reference": "3.1",
                "accepted": False,
                "views": {
                    "3.1": {"slabs_m": [[ring]], "verticals_m": [[ring], [ring]], "residual_mm": 1}
                },
                "levels": [
                    {
                        "label": f"Этаж {n}",
                        "zone": "tower",
                        "grid": "1",
                        "slab_view": "3.1",
                        "vertical_view": "3.1",
                        "top_mm": z,
                        "thickness_mm": t,
                        "vertical_top_mm": end,
                        "note": "",
                    }
                    for n, z, t, end in [
                        (1, 0, 200, 3160),
                        (2, 3360, 200, None),
                        (3, 6720, 200, None),
                        (4, 10080, None, None),
                    ]
                ],
            },
        }
    )


def test_suggestion_never_joins_missing_floors_or_foreign_grids() -> None:
    draft = _scene(uuid.uuid4(), uuid.uuid4(), "a" * 64)
    levels = draft.site.levels
    assert cad_draft_heights._above(draft, 1) == levels[2]
    levels[2].grid = "2"
    assert cad_draft_heights._above(draft, 1) is None
    levels[2].grid = "1"
    levels[2].label = "Этаж 5"
    assert cad_draft_heights._above(draft, 1) is None
    draft.isolated = True
    assert cad_draft_heights._above(draft, 0) is None


def test_unresolved_interval_requires_consistent_section_and_schedule() -> None:
    draft = _scene(uuid.uuid4(), uuid.uuid4(), "a" * 64)
    proof = CadDraftHeightEvidence(
        next_top_mm=6720, matched=True, clear_mm=[3110, 3160], pages=[2], notes=[]
    )
    draft.site.levels[1].height_evidence = proof

    def candidate() -> int | None:
        state = cad_draft_heights._resolve(draft, "a" * 64, {}).levels["3.1:3360"]
        assert state.height_mm is None
        return state.suggested_mm

    assert candidate() is None
    proof.clear_mm = [3160]
    assert candidate() == 3160
    proof.matched = False
    assert candidate() is None
    proof.matched = True
    proof.next_top_mm = 6700
    assert candidate() is None


def test_repeated_surface_is_only_a_preview_between_matching_plans() -> None:
    draft = _scene(uuid.uuid4(), uuid.uuid4(), "a" * 64)
    rows = draft.site.levels
    for i, row in enumerate(rows):
        row.slab_view = ("2.1", "3.1", "3.1", "4.1")[i]
        draft.site.views[row.slab_view] = draft.site.views["3.1"]
        row.thickness_mm = 200 if i in (0, 3) else None
        row.vertical_top_mm = None
        if i < 3:
            row.height_evidence = CadDraftHeightEvidence(
                next_top_mm=rows[i + 1].top_mm,
                matched=True,
                clear_mm=[3110, 3160],
                pages=[1, 5, 6],
                notes=[],
            )
    digest = cad_draft_heights._digest(draft)
    preview = cad_draft_heights._resolve(draft, digest, {})
    levels = list(preview.levels.values())
    assert [r.suggested_mm for r in levels] == [3160, 3160, 3160, None]
    assert [r.suggested_thickness_mm for r in levels] == [None, 200, 200, None]
    assert all(r.height_mm is None for r in levels)
    assert levels[1].thickness_mm is None and levels[0].next_thickness_mm is None
    assert cad_draft_heights._digest(draft) == digest

    edit = CadDraftHeight(version=1, parts_mm={"0": 3200}, source="")
    changed = cad_draft_heights._resolve(draft, digest, {"2.1:0": edit}).levels
    assert changed["3.1:3360"].suggested_thickness_mm is None
    assert changed["2.1:0"].suggested_mm is None
    assert changed["3.1:6720"].suggested_thickness_mm == 200
    edit = CadDraftHeight(version=1, parts_mm={}, thickness_mm=250, source="")
    changed = cad_draft_heights._resolve(draft, digest, {"3.1:3360": edit}).levels
    assert changed["2.1:0"].suggested_mm == 3110
    assert changed["3.1:3360"].suggested_thickness_mm is None
    assert changed["3.1:3360"].suggested_mm == 3160

    assert not cad_draft_heights._repeat_depths(draft, {"2.1:0": edit})
    rows[-1].thickness_mm = 250
    assert not cad_draft_heights._repeat_depths(draft, {})
    rows[-1].thickness_mm = 200
    proof = rows[1].height_evidence
    assert proof
    proof.matched = False
    assert not cad_draft_heights._repeat_depths(draft, {})
    proof.matched = True
    proof.clear_mm = [3110]
    assert not cad_draft_heights._repeat_depths(draft, {})
    proof.clear_mm = [3160]
    rows[2].grid = "2"
    assert not cad_draft_heights._repeat_depths(draft, {})


async def test_height_history(
    db_session: AsyncSession,
    fake_storage: FakeObjectStorage,
    build_api: Callable[..., AsyncClient],
    second_workspace: Workspace,
) -> None:
    project, revision = await _seed_revision(db_session)
    db_session.add_all([Sheet(revision_id=revision.id, page_index=i) for i in range(9)])
    await db_session.flush()
    await cad_mask_import.publish(
        db_session, fake_storage, FLAG_ON, project.id, revision.id, _snapshot(), None
    )
    source = (await cad_mask_import.building(db_session, fake_storage, project)).sources[0]
    draft = _scene(source.job_id, revision.id, source.sha256)
    raw = (
        cad_site_drafts.DraftFile(
            version="site_drafts.v1",
            project_id=project.id,
            pdf="a" * 64,
            register_sha256="b" * 64,
            drafts=[draft],
        )
        .model_dump_json()
        .encode()
    )
    await fake_storage.put_bytes(
        cad_site_drafts.key(project, source),
        raw,
        content_type="application/json",
        metadata={"sha256": hashlib.sha256(raw).hexdigest()},
    )
    await db_session.commit()
    base = f"/api/v1/projects/{project.id}/cad/building3d/masks"
    url = base + "/heights"
    level = "3.1:3360"
    async with build_api(make_context(), settings=FLAG_ON) as client:
        original = (await client.get(base)).json()
        before = original["draft_heights"]["test"]
        row = before["levels"][level]
        assert row["height_mm"] is None and row["suggested_mm"] == 3160
        assert before["levels"]["3.1:6720"]["suggested_mm"] is None
        body = {
            "level": level,
            "job_id": str(source.job_id),
            "inputs_sha256": before["inputs_sha256"],
            "previous_version": 0,
            "action": "apply",
            "parts": [1],
            "height_mm": 3000,
        }
        assert (await client.post(url, json={**body, "inputs_sha256": "0" * 64})).status_code == 409
        invalid: list[dict[str, object]] = [
            {"parts": [2]},
            {"parts": []},
            {"parts": [0, 0]},
            {"height_mm": 3161},
            {"height_mm": 0},
            {"thickness_mm": 150},
            {"level": "3.1:10080"},
        ]
        for bad in invalid:
            assert (await client.post(url, json={**body, **bad})).status_code == 422
        result = (await client.post(url, json=body)).json()
        assert result["levels"][level]["parts_mm"] == {"1": 3000}
        assert not result["levels"]["3.1:0"]["parts_mm"]
        assert (await client.post(url, json=body)).status_code == 409
        whole = {
            **body,
            "parts": None,
            "height_mm": 3100,
            "thickness_mm": 250,
            "previous_version": 1,
        }
        result = (await client.post(url, json=whole)).json()
        assert result["levels"]["3.1:0"]["height_mm"] == 3110
        assert not result["levels"][level]["parts_mm"]
        assert result["levels"][level]["height_mm"] == 3100
        assert (
            await client.post(
                url,
                json={
                    **whole,
                    "level": "3.1:6720",
                    "previous_version": 2,
                    "height_mm": None,
                    "thickness_mm": 300,
                },
            )
        ).status_code == 422
        saved = (await client.get(base)).json()
        assert saved["draft_heights"]["test"] == result
        assert saved["drafts"] == original["drafts"] and saved["preview"] == original["preview"]
        undo = {**body, "parts": None, "action": "undo", "height_mm": None, "previous_version": 2}
        restored = (await client.post(url, json=undo)).json()
        assert restored["levels"][level]["parts_mm"] == {"1": 3000}
        assert restored["levels"]["3.1:0"]["height_mm"] == 3160
        reset = (await client.post(url, json={**undo, "previous_version": 3})).json()
        assert reset["levels"] == before["levels"] and reset["version"] == 4
    async with build_api(make_context(Role.VIEWER), settings=FLAG_ON) as viewer:
        assert (await viewer.post(url, json=body)).status_code == 403
    async with build_api(make_context(), settings=FLAG_OFF) as disabled:
        assert (await disabled.post(url, json=body)).status_code == 403
    async with build_api(
        make_context(platform_admin=False, workspace_id=second_workspace.id), settings=FLAG_ON
    ) as other:
        assert (await other.post(url, json=body)).status_code == 404
