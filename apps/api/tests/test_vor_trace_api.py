"""Трассировка ВОР на синтетических элементах и листах (ADR-0081)."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1 import cad_vor_collect, cad_vor_fill
from app.contracts.cad_clashes import ClashDecisionState, ClashSeverity, ClashType
from app.contracts.cad_constructions import CadValueSource
from app.contracts.vor_fill import (
    VorElementContribution,
    VorFillRead,
    VorObjectRead,
    VorTracePageRead,
    VorVerificationStatus,
)
from app.models import Project, Workspace
from app.services import (
    cad_clash_decisions,
    cad_clash_report,
    monolith_report,
    vor_fill,
    vor_fill_export_sheets,
    vor_trace,
)
from tests.conftest import FakeObjectStorage, clean_settings, make_context
from tests.test_cad_clash_reports import _clash, _report
from tests.test_cad_vor_api import _project, _upload, vor_settings
from tests.test_cad_vor_import import HEADER
from tests.test_vor_fill import REVISION, SOURCE, _with_levels, group, item, link, opening

KEY = "monolith_wall|200|"
GUID = "3$_" + "aB1" * 6 + "Z"
ORDER: tuple[VorVerificationStatus, ...] = (
    "hold_do_not_guess",
    "clash_open",
    "incomplete",
    "review_pending",
    "assumed",
    "verified",
)


def _object(
    status: VorVerificationStatus = "verified", resolution: str | None = None
) -> VorObjectRead:
    return VorObjectRead(
        group_key=KEY,
        kind="construction",
        title="Стена",
        quantities=[],
        incomplete=False,
        sources=[],
        verification_status=status,
        contributions=(
            VorElementContribution(
                element_id="wall-1",
                discipline="AR",
                storey_floor=0,
                resolution_source=resolution,
                completeness_flags=("missing_ifc_export",),
            ),
        ),
    )


@pytest.mark.parametrize("resolution", [None, "default", "skill_assumption", "confirmed"])
def test_guid_is_verbatim_and_resolution_is_unchanged(resolution: str | None) -> None:
    obj = _object(resolution=resolution)
    (entry,) = vor_trace.build_trace_entries(
        [obj], ifc_guid_map={"wall-1": GUID}, ifc_namespace="model_ifc", ifc_build_id="v1"
    )
    part = entry.contribution
    assert part.global_id == GUID
    assert (part.ifc_namespace, part.ifc_build_id) == ("model_ifc", "v1")
    assert part.resolution_source == resolution
    assert "missing_ifc_export" not in part.completeness_flags
    assert obj.contributions[0].global_id is None
    assert obj.contributions[0].completeness_flags == ("missing_ifc_export",)


@pytest.mark.parametrize(
    ("source", "expected"),
    [
        ("manual", "confirmed"),
        ("observed", "auto_parsed"),
        ("derived", "rule_derived"),
        ("assumption", "skill_assumption"),
        (None, None),
    ],
)
def test_door_without_contributions_maps_height_source(
    source: CadValueSource | None, expected: str | None
) -> None:
    sheet = vor_fill.SheetObjects(SOURCE, [], [opening()], 2100, door_height_source=source)
    (door,) = vor_fill.build_objects([sheet], [])
    assert not door.contributions
    door.verification_status = "verified"
    (entry,) = vor_trace.build_trace_entries([door])
    part = entry.contribution
    assert part.resolution_source == expected
    assert part.quantities == door.quantities
    assert "unknown_floor_assignment" in part.completeness_flags
    assumed = expected == "skill_assumption"
    assert ("skill_assumption" in part.completeness_flags) == assumed
    assert vor_fill_export_sheets.is_assumed(part) == assumed
    status: VorVerificationStatus = "assumed" if assumed else "verified"
    assert entry.verification_status == status
    fill = VorFillRead(
        document_id=None,
        has_vor=True,
        items=[],
        objects=[door],
        unlinked=[door],
        unavailable=[],
        warnings=[],
        skipped_sheets=[],
    )
    readiness = vor_trace.build_readiness(fill)
    assert readiness.by_flag.get("skill_assumption", 0) == int(assumed)
    assert readiness.by_status[status] == 1


@pytest.mark.parametrize("bad", [None, "", GUID[:-1], GUID + "0", "4" + GUID[1:], GUID[:-1] + "!"])
def test_missing_or_invalid_guid(bad: str | None) -> None:
    mapping = {"wall-1": bad} if bad is not None else None
    (entry,) = vor_trace.build_trace_entries([_object()], ifc_guid_map=mapping)
    assert entry.contribution.global_id is None
    assert entry.contribution.ifc_namespace is None
    assert "missing_ifc_export" in entry.contribution.completeness_flags


def test_repeated_element_id_does_not_share_export_between_floors() -> None:
    obj = _object()
    (part,) = obj.contributions
    exported = part.model_copy(
        update={"global_id": GUID, "ifc_namespace": "ifc_core", "ifc_build_id": "v2"}
    )
    obj.contributions = (exported, part.model_copy(update={"storey_floor": 1}))
    first, second = cad_vor_fill._trace_entries([obj])
    assert first.contribution.global_id == GUID and first.contribution.ifc_build_id == "v2"
    assert second.contribution.global_id is None
    assert "missing_ifc_export" in second.contribution.completeness_flags


def test_current_remarks_clashes_and_severity() -> None:
    (entry,) = vor_trace.build_trace_entries(
        [_object()],
        open_remarks_by_key={KEY: ["note-2", "note-1", "note-2"]},
        clashes_by_key={
            "wall-1": [
                _clash(1, severity=ClashSeverity.MINOR),
                _clash(2, severity=ClashSeverity.MAJOR),
                _clash(
                    3, severity=ClashSeverity.BLOCKER, decision_state=ClashDecisionState.DISMISSED
                ),
            ]
        },
    )
    part = entry.contribution
    assert entry.verification_status == "clash_open"
    assert part.open_remark_ids == ("note-1", "note-2")
    assert part.clash_fingerprints == (_clash(1).clash_fingerprint, _clash(2).clash_fingerprint)
    assert part.max_clash_severity == ClashSeverity.MAJOR
    assert {"open_remark", "open_clash_major"}.issubset(part.completeness_flags)


def test_worst_status_is_independent_of_order() -> None:
    for index, expected in enumerate(ORDER):
        assert vor_trace.worst_verification_status(ORDER[index:]) == expected
        assert vor_trace.worst_verification_status(reversed(ORDER[index:])) == expected


def test_double_allocation_requires_distinct_rows_same_unit_and_work() -> None:
    first = link(KEY, item("Бетон стен", "м³", 1))
    objects = {KEY: _object()}
    other_work = link(KEY, item("Опалубка монолитных стен", "м3", 1))
    other_unit = link(KEY, item("Бетон стен", "м²", 1))
    links = [first, first, other_work, other_unit]
    assert not vor_trace.detect_double_allocation_risks(links, objects)
    links.append(link(KEY, item("Бетонирование стен", "куб. м", 1)))
    assert vor_trace.detect_double_allocation_risks(links, objects) == {
        KEY: ["double_allocation_risk"]
    }


@pytest.mark.parametrize(
    ("work", "concrete"),
    [
        ("Монолитные стены с армированием", "Бетон монолитных стен"),
        ("Монолитные стены с опалубкой", "Бетон монолитных стен"),
        ("Устройство плиты перекрытия", "Бетон плиты перекрытия"),
    ],
)
def test_double_allocation_for_concrete_work(work: str, concrete: str) -> None:
    links = [link(KEY, item(work, "м³", 1)), link(KEY, item(concrete, "м³", 1, 2))]
    assert vor_trace.detect_double_allocation_risks(links, {KEY: _object()}) == {
        KEY: ["double_allocation_risk"]
    }


def test_concrete_formwork_and_rebar_are_distinct_even_in_the_same_unit() -> None:
    names = ("Бетон стен", "Опалубка стен", "Арматура стен")
    links = [link(KEY, item(name, "м³", 1, row)) for row, name in enumerate(names, 1)]
    assert not vor_trace.detect_double_allocation_risks(links, {KEY: _object()})


def test_readiness_counts_each_object_once() -> None:
    objects = [_object(status).model_copy(update={"group_key": status}) for status in ORDER]
    objects[0].kr_ar_status = "conflict_hold"
    objects[0].completeness_flags = ("kr_ar_conflict", "hold_do_not_guess")
    objects[1].kr_ar_status = "ar_suppressed_by_kr"
    objects[2].contributions *= 2
    links = [link("verified", item("Бетон стен", "м3", 1, i)) for i in (1, 2)]
    fill = VorFillRead(
        document_id=None,
        has_vor=True,
        items=vor_fill.compare(links, {obj.group_key: obj for obj in objects}),
        objects=objects,
        unlinked=objects[:-1],
        unavailable=[],
        warnings=[],
        skipped_sheets=[],
    )
    result = vor_trace.build_readiness(fill)
    assert result.total_objects == 6
    assert result.by_status == dict.fromkeys(ORDER, 1)
    assert result.kr_ar_conflicts == result.suppressed_ar_count == 1
    assert result.double_allocation_count == result.by_flag["double_allocation_risk"] == 1
    assert result.by_flag["missing_ifc_export"] == 6
    assert result.unlinked_objects == 5


@pytest.fixture
def sheets(monkeypatch: pytest.MonkeyPatch) -> None:
    collected = cad_vor_collect._Collected()
    collected.sheets.append(
        vor_fill.SheetObjects(
            _with_levels(0, -1, 0, 2), [group("monolith_wall"), group()], [], None
        )
    )
    monkeypatch.setattr(cad_vor_collect, "collect", AsyncMock(return_value=collected))


async def _positions(api: AsyncClient, project_id: str) -> list[str]:
    rows: list[list[object]] = [
        HEADER,
        [1, "Бетон стен", "м3", 2],
        [2, "Бетонирование стен", "м3", 3],
    ]
    uploaded = await _upload(api, project_id, rows)
    assert uploaded.status_code == 201, uploaded.text
    base = f"/api/v1/projects/{project_id}/cad/vor"
    listed = await api.get(f"{base}/{uploaded.json()['id']}/items")
    return [str(row["id"]) for row in listed.json()["items"]]


@pytest.mark.usefixtures("sheets")
async def test_trace_routes_and_readiness(build_api: Callable[..., AsyncClient]) -> None:
    async with build_api(make_context(), settings=vor_settings()) as api:
        project_id = await _project(api)
        base = f"/api/v1/projects/{project_id}"
        ids = await _positions(api, project_id)
        url = f"{base}/cad/vor/links/{KEY}"
        response = await api.put(url, json={"vor_item_ids": ids[:1]})
        assert response.status_code == 200, response.text
        assert (await api.get(f"{base}/vor/items/{ids[1]}/trace")).json()["total"] == 0
        for path in (f"items/{ids[0]}", f"objects/{KEY}"):
            trace = f"{base}/vor/{path}/trace"
            result = await api.get(trace, params={"limit": 1, "offset": 1})
            assert result.status_code == 200, result.text
            page = VorTracePageRead.model_validate_json(result.content)
            assert (page.total, page.limit, page.offset) == (3, 1, 1)
            (entry,) = page.entries
            assert str(entry.vor_item_id) == ids[0] and entry.group_key == KEY
            assert entry.contribution.storey_floor == 0
            assert entry.contribution.revision_id == REVISION
            assert "missing_ifc_export" in entry.contribution.completeness_flags
            filtered = await api.get(trace, params={"floor": -1, "status": "review_pending"})
            assert filtered.json()["total"] == 1
            assert filtered.json()["entries"][0]["contribution"]["storey_floor"] == -1
            assert (await api.get(f"{trace}?floor=0&status=verified")).json()["total"] == 0
            assert (await api.get(f"{trace}?limit=999")).json()["limit"] == 500
            assert (await api.get(f"{trace}?limit=0")).json()["limit"] == 1
            assert (await api.get(f"{trace}?offset=3")).json()["entries"] == []
            assert (await api.get(f"{trace}?status=bogus")).status_code == 422
        assert (await api.put(url, json={"vor_item_ids": ids})).status_code == 200
        risk = await api.get(f"{base}/vor/items/{ids[0]}/trace")
        part = risk.json()["entries"][0]["contribution"]
        assert "double_allocation_risk" in part["completeness_flags"]
        readiness = await api.get(f"{base}/vor/readiness")
        assert readiness.status_code == 200, readiness.text
        counts = vor_trace.VorReadinessRead.model_validate_json(readiness.content)
        assert counts.total_objects == counts.by_status["review_pending"] == 2
        assert counts.unlinked_objects == counts.double_allocation_count == 1
        assert counts.kr_ar_conflicts == counts.suppressed_ar_count == 0
        fill = (await api.get(f"{base}/vor/fill")).json()
        assert all(not obj["contributions"] for obj in fill["objects"])


@pytest.mark.usefixtures("sheets")
async def test_kr_authority_is_opt_in(
    build_api: Callable[..., AsyncClient], monkeypatch: pytest.MonkeyPatch
) -> None:
    floor = SimpleNamespace(
        revision_id=REVISION, page=1, group_key="building", label="2 эт.", outcome="diverged"
    )
    report = AsyncMock(return_value=SimpleNamespace(stale=False, floors=[floor]))
    monkeypatch.setattr(monolith_report, "view", report)
    async with build_api(make_context(), settings=vor_settings()) as api:
        base = f"/api/v1/projects/{await _project(api)}/vor"
        assert (await api.get(f"{base}/readiness")).json()["kr_ar_conflicts"] == 0
        report.assert_not_awaited()
    settings = clean_settings(feature_flags="cad.export=true,vor.kr_authority=true")
    async with build_api(make_context(), settings=settings) as api:
        counts = (await api.get(f"{base}/readiness")).json()
        assert counts["kr_ar_conflicts"] == counts["by_status"]["hold_do_not_guess"] == 1
        floor.outcome, floor.source = "matched", "kr"
        counts = (await api.get(f"{base}/readiness")).json()
        assert counts["suppressed_ar_count"] == 1 and counts["kr_ar_conflicts"] == 0


@pytest.mark.usefixtures("sheets")
async def test_dismissed_clash_does_not_block_readiness(
    build_api: Callable[..., AsyncClient],
    db_session: AsyncSession,
    fake_storage: FakeObjectStorage,
) -> None:
    context = make_context()
    settings = clean_settings(feature_flags="cad.export=true,cad.clashes=true")
    async with build_api(context, settings=settings) as api:
        project_id = uuid.UUID(await _project(api))
        project = await db_session.get(Project, project_id)
        assert project is not None
        clash = _clash(
            group_key="building",
            floor_label="2 эт.",
            ar_sheet_ref=f"{REVISION}:1:1",
            clash_type=ClashType.MONOLITH_CONCRETE_OFFSET,
        )
        report = _report(clash, computed_at=await cad_clash_report.current_moment(db_session))
        report.project_id = project.id
        report.inputs.input_counts = await cad_clash_report.input_counts(db_session, project.id)
        await cad_clash_report.save(fake_storage, project, report)
        base = f"/api/v1/projects/{project_id}/vor"
        assert (await api.get(f"{base}/readiness")).json()["by_status"]["clash_open"] == 1
        trace = await api.get(f"{base}/objects/{KEY}/trace?status=clash_open")
        (entry,) = VorTracePageRead.model_validate_json(trace.content).entries
        assert entry.contribution.storey_floor == 2
        assert entry.contribution.clash_fingerprints == (clash.clash_fingerprint,)
        await cad_clash_decisions.dismiss_clash(
            db_session,
            project_id=project_id,
            fingerprint=clash.clash_fingerprint,
            reason="Проверено",
            user_id=context.principal.user_id,
        )
        await db_session.commit()
        assert (await api.get(f"{base}/readiness")).json()["by_status"]["clash_open"] == 0


async def test_foreign_project_and_item_are_hidden(
    build_api: Callable[..., AsyncClient], second_workspace: Workspace
) -> None:
    second_id = second_workspace.id
    async with build_api(make_context(), settings=vor_settings()) as api:
        project = await _project(api)
        other = await _project(api)
        item_id = (await _positions(api, other))[0]
        base = f"/api/v1/projects/{project}/vor"
        assert (await api.get(f"{base}/items/{item_id}/trace")).status_code == 404
    stranger = make_context(platform_admin=False, workspace_id=second_id)
    async with build_api(stranger, settings=vor_settings()) as api:
        for path in ("readiness", f"items/{item_id}/trace", f"objects/{KEY}/trace"):
            assert (await api.get(f"/api/v1/projects/{other}/vor/{path}")).status_code == 404


async def test_trace_requires_cad_export(build_api: Callable[..., AsyncClient]) -> None:
    async with build_api(make_context(), settings=vor_settings(flag=False)) as api:
        base = f"/api/v1/projects/{uuid.uuid4()}/vor"
        for path in ("readiness", f"items/{uuid.uuid4()}/trace", f"objects/{KEY}/trace"):
            assert (await api.get(f"{base}/{path}")).status_code == 403
