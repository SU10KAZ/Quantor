"""Листы-источники расчётов (ADR-0079): приём `sources.json`, свод листов и открытый лист."""

from __future__ import annotations

import json
import math
import threading
import uuid
from collections.abc import AsyncIterator, Callable, Sequence
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import event, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.contracts.tender_exchange import (
    MAX_SOURCE_SHEET_OBJECTS,
    CalcElement,
    CalcPolyline,
    CalcSourcePlace,
    CalcViewFile,
)
from app.core.workspace import DEV_WORKSPACE_ID
from app.domain import DocumentKind, Role
from app.models import (
    Document,
    DocumentRevision,
    Project,
    Sheet,
    TenderCalcVersion,
    Workspace,
)
from app.services import projects as projects_service
from app.services import tender_calc_import, tender_sources
from app.storage.base import StorageUnavailableError
from tests.conftest import FakeObjectStorage, clean_settings, make_context
from tests.test_tender_exchange import (
    VIEW_KEY,
    _codes,
    _project_with_release,
    _settings,
    _upload,
    _url,
    _view_file,
    build_package,
)

# Мм на точку листа 1:100.
SCALE = 35.2778
TURN = math.radians(20)
SHIFT = (12000.0, -3000.0)
# Точка листа -> мм вида: лист в мм кадра листа (X·k, -Y·k), поворот на 20° и сдвиг.
MM_FROM_PT = [
    SCALE * math.cos(TURN),
    SCALE * math.sin(TURN),
    SHIFT[0],
    SCALE * math.sin(TURN),
    -SCALE * math.cos(TURN),
    SHIFT[1],
]
AREA = [50.0, 50.0, 500.0, 400.0]


def _view_point(x_pt: float, y_pt: float, z: int = 100) -> list[int]:
    a, b, c, d, e, f = MM_FROM_PT
    return [round(a * x_pt + b * y_pt + c), round(d * x_pt + e * y_pt + f), z]


def _sheet_point(x_pt: float, y_pt: float, z: int = 100) -> list[int]:
    return [round(x_pt * SCALE), round(-y_pt * SCALE), z]


def _close(actual: list[int], expected: list[int]) -> bool:
    """Расхождение только от округления до целых мм."""
    return len(actual) == 3 and all(abs(a - b) <= 1 for a, b in zip(actual, expected, strict=True))


def _view() -> dict[str, Any]:
    base = _view_file()
    line = base["polylines"][0]
    element = base["elements"][0]
    axis = [round(1000 * math.cos(TURN)), round(1000 * math.sin(TURN)), 0]
    return {
        **base,
        "polylines": [
            {**line, "pts": [_view_point(100, 100), _view_point(200, 100)]},
            # Другой этаж типового листа.
            {**line, "id": "floor-5", "floors": ["5"], "pts": line["pts"]},
            # За прямоугольником плана.
            {**line, "id": "away", "pts": [_view_point(900, 900), _view_point(950, 900)]},
        ],
        "elements": [
            {**element, "pos": _view_point(150, 120), "axis": axis},
            # В пределах запаса 20 pt от прямоугольника.
            {**element, "id": "edge", "pos": _view_point(515, 100), "axis": None},
            {**element, "id": "out", "pos": _view_point(530, 100), "axis": None},
        ],
    }


def _place(label: str = "К9 · 4 эт.", **patch: Any) -> dict[str, Any]:
    return {
        "view_key": VIEW_KEY,
        "floors": ["4"],
        "label": label,
        "area_pt": AREA,
        "mm_from_pt": MM_FROM_PT,
        "axes": ["1", "А"],
        "max_mm": 40,
        **patch,
    }


def _sheet(revision: uuid.UUID, page: int = 0, **patch: Any) -> dict[str, Any]:
    return {
        "revision_id": str(revision),
        "page_index": page,
        "title": "План отопления, 4 этаж",
        "kind": "plan",
        "codes": ["OV-PEX-16"],
        "places": [_place()],
        "marks": [
            {"area_pt": [140, 110, 160, 130], "text": "КВ-2", "codes": ["OV-KV"], "ids": ["KV-1"]}
        ],
        **patch,
    }


async def _revision(
    session: AsyncSession, project: Project, *, pages: int = 2, name: str = "ИОС4"
) -> uuid.UUID:
    document = Document(project_id=project.id, display_name=name, document_kind=DocumentKind.PDF)
    session.add(document)
    await session.flush()
    revision = DocumentRevision(
        document_id=document.id,
        source_filename="ios.pdf",
        source_mime="application/pdf",
        source_size=1,
        source_sha256="c" * 64,
        storage_key=f"test/{uuid.uuid4()}",
    )
    session.add(revision)
    await session.flush()
    session.add_all(Sheet(revision_id=revision.id, page_index=page) for page in range(pages))
    await session.commit()
    return revision.id


def _sheet_url(project_id: object, revision: object, page: int = 0) -> str:
    return _url(project_id, f"source-sheet?revision_id={revision}&page_index={page}")


# --------------------------------------------------------------------------- приём


async def test_upload_stores_sheet_files_and_lists_them_in_the_version(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
) -> None:
    project, release = await _project_with_release(db_session)
    revision = await _revision(db_session, project)
    sheets = [_sheet(revision), _sheet(revision, 1, kind="scheme", places=[], marks=[])]
    async with build_api(make_context(), settings=_settings()) as api:
        created = await _upload(api, project, build_package(project, release, sources=sheets))
        assert created.status_code == 201, created.text
        detail = (await api.get(_url(project.id, f"calc-versions/{created.json()['id']}"))).json()

    assert detail["sources"] == [
        {
            "revision_id": str(revision),
            "page_index": 0,
            "document_title": "ИОС4",
            "title": "План отопления, 4 этаж",
            "kind": "plan",
            "rows": 2,
            "marks": 1,
        },
        {
            "revision_id": str(revision),
            "page_index": 1,
            "document_title": "ИОС4",
            "title": "План отопления, 4 этаж",
            "kind": "scheme",
            "rows": 1,
            "marks": 0,
        },
    ]
    version = (await db_session.execute(select(TenderCalcVersion))).scalar_one()
    stored = version.sources[0]
    assert stored["object_key"] == (
        f"projects/{project.id}/tender/calcs/{version.id}/sources/{revision}_0.json"
    )
    assert stored["places"] == [{"label": "К9 · 4 эт.", "view_key": VIEW_KEY, "floors": ["4"]}]
    assert json.loads(fake_storage.objects[stored["object_key"]])["marks"][0]["text"] == "КВ-2"


async def test_package_without_sources_is_still_accepted(
    db_session: AsyncSession, build_api: Callable[..., AsyncClient]
) -> None:
    project, release = await _project_with_release(db_session)
    async with build_api(make_context(), settings=_settings()) as api:
        created = await _upload(api, project, build_package(project, release))
        assert created.status_code == 201, created.text
        detail = (await api.get(_url(project.id, f"calc-versions/{created.json()['id']}"))).json()
        listed = (await api.get(_url(project.id, "source-sheets"))).json()
    assert detail["sources"] == [] and listed == {"sheets": []}


@pytest.mark.parametrize(
    ("case", "code"),
    [
        ("sheet_code", "TENDER_PACKAGE_INVALID"),
        ("mark_code", "TENDER_PACKAGE_INVALID"),
        ("foreign_revision", "TENDER_PACKAGE_INVALID"),
        ("missing_page", "TENDER_PACKAGE_INVALID"),
        ("view_not_in_release", "TENDER_VIEW_UNKNOWN"),
        ("view_not_in_package", "TENDER_VIEW_UNKNOWN"),
        ("degenerate_matrix", "TENDER_PACKAGE_INVALID"),
        ("repeated_sheet", "TENDER_PACKAGE_INVALID"),
        ("price", "TENDER_PRICE_FORBIDDEN"),
    ],
)
async def test_broken_sources_are_refused(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    case: str,
    code: str,
) -> None:
    project, release = await _project_with_release(db_session)
    revision = await _revision(db_session, project)
    other = await projects_service.create_project(
        db_session, workspace_id=DEV_WORKSPACE_ID, name="Другой"
    )
    foreign = await _revision(db_session, other)
    view: dict[str, Any] | None = None
    if case == "view_not_in_package":
        # Вид есть в выпуске, но пакет привёз геометрию только другого вида того же выпуска.
        second = f"{uuid.uuid4()}:0:1"
        release.views = [*release.views, {**release.views[0], "key": second}]
        await db_session.commit()
        view = _view_file(second)
    sheets = {
        "sheet_code": [_sheet(revision, codes=["NO-SUCH"])],
        "mark_code": [
            _sheet(revision, marks=[{"area_pt": AREA, "text": "x", "codes": ["NO-SUCH"]}])
        ],
        "foreign_revision": [_sheet(foreign)],
        "missing_page": [_sheet(revision, 7)],
        "view_not_in_release": [_sheet(revision, places=[_place(view_key=f"{uuid.uuid4()}:0:1")])],
        "view_not_in_package": [_sheet(revision)],
        "degenerate_matrix": [_sheet(revision, places=[_place(mm_from_pt=[1, 1, 0, 1, 1, 0])])],
        "repeated_sheet": [_sheet(revision), _sheet(revision)],
        "price": [_sheet(revision, title="Стоимость работ")],
    }[case]
    data = build_package(project, release, view=view, sources=sheets)
    async with build_api(make_context(), settings=_settings()) as api:
        response = await _upload(api, project, data)
    assert response.status_code == 422, response.text
    assert set(_codes(response)) == {code}, response.text
    assert all(
        item["path"].startswith("sources.json") for item in response.json()["detail"]["violations"]
    )
    if case in ("foreign_revision", "missing_page"):
        (violation,) = response.json()["detail"]["violations"]
        assert violation["path"] == "sources.json: sheets[0]"
        assert violation["message"] == "Листа нет среди документов проекта"
    assert not fake_storage.objects


# --------------------------------------------------------------------------- свод и открытый лист


async def test_sheet_list_sums_active_calcs_and_filters_by_revision(
    db_session: AsyncSession, build_api: Callable[..., AsyncClient]
) -> None:
    project, release = await _project_with_release(db_session)
    first = await _revision(db_session, project)
    second = await _revision(db_session, project, name="ИОС5")
    heating = build_package(
        project, release, sources=[_sheet(first), _sheet(second, 1, places=[], marks=[])]
    )
    water = build_package(
        project,
        release,
        system="water_supply",
        title="Водоснабжение",
        sources=[_sheet(first, places=[_place(), _place("К9 · 5 эт.", floors=["5"])])],
    )
    async with build_api(make_context(), settings=_settings()) as api:
        for data in (heating, water):
            response = await _upload(api, project, data)
            assert response.status_code == 201, response.text
        listed = (await api.get(_url(project.id, "source-sheets"))).json()["sheets"]
        only = (await api.get(_url(project.id, f"source-sheets?revision_id={second}"))).json()

    by_key = {(item["revision_id"], item["page_index"]): item for item in listed}
    assert [(item["revision_id"], item["page_index"]) for item in listed] == sorted(by_key)
    assert by_key[(str(first), 0)] == {
        "revision_id": str(first),
        "page_index": 0,
        "title": "План отопления, 4 этаж",
        "kind": "plan",
        "disciplines": ["mech"],
        "places": ["К9 · 4 эт.", "К9 · 5 эт."],
        # Один вид с одной подписью из двух расчётов - один раз.
        "views": [
            {"view_key": VIEW_KEY, "label": "К9 · 4 эт."},
            {"view_key": VIEW_KEY, "label": "К9 · 5 эт."},
        ],
        "calcs": 2,
        "rows": 4,
        "marks": 2,
    }
    assert [item["revision_id"] for item in only["sheets"]] == [str(second)]


async def test_open_sheet_moves_geometry_into_the_sheet_frame(
    db_session: AsyncSession, build_api: Callable[..., AsyncClient]
) -> None:
    project, release = await _project_with_release(db_session)
    revision = await _revision(db_session, project)
    # Один вид дважды: объекты второго плана получают суффикс.
    sheet = _sheet(revision, places=[_place(), _place("Фрагмент")])
    data = build_package(project, release, view=_view(), sources=[sheet])
    async with build_api(make_context(), settings=_settings()) as api:
        created = await _upload(api, project, data)
        assert created.status_code == 201, created.text
        response = await api.get(_sheet_url(project.id, revision))
        assert response.status_code == 200, response.text
        empty = await api.get(_sheet_url(project.id, revision, 1))

    assert empty.status_code == 404
    body = response.json()
    assert body["mm_per_pt"] == pytest.approx(SCALE)
    assert (body["title"], body["kind"]) == ("План отопления, 4 этаж", "plan")
    (calc,) = body["calcs"]
    assert calc["base_stale"] is False
    assert [row["code"] for row in calc["rows"]] == ["OV-PEX-16", "OV-KV"]
    assert calc["marks"][0]["ids"] == ["KV-1"]
    assert [place["label"] for place in calc["places"]] == ["К9 · 4 эт.", "Фрагмент"]

    assert [line["id"] for line in calc["polylines"]] == ["T1-1-a", "T1-1-a#2"]
    assert [item["id"] for item in calc["elements"]] == ["KV-1", "edge", "KV-1#2", "edge#2"]
    line = calc["polylines"][0]
    assert line["floors"] is None
    assert _close(line["pts"][0], _sheet_point(100, 100))
    assert _close(line["pts"][1], _sheet_point(200, 100))
    element = calc["elements"][0]
    assert _close(element["pos"], _sheet_point(150, 120))
    # Ось вида повёрнута на 20° - в кадре листа она снова вдоль X, длина прежняя.
    assert _close(element["axis"], [1000, 0, 0])


async def test_open_sheet_flags_stale_base(
    db_session: AsyncSession, build_api: Callable[..., AsyncClient]
) -> None:
    project, release = await _project_with_release(db_session, current_dxf="e" * 64)
    revision = await _revision(db_session, project)
    data = build_package(project, release, sources=[_sheet(revision)])
    async with build_api(make_context(), settings=_settings()) as api:
        await _upload(api, project, data)
        body = (await api.get(_sheet_url(project.id, revision))).json()
    assert body["calcs"][0]["base_stale"] is True


async def test_superseded_and_withdrawn_versions_leave_the_sheets(
    db_session: AsyncSession, build_api: Callable[..., AsyncClient]
) -> None:
    project, release = await _project_with_release(db_session)
    revision = await _revision(db_session, project)
    old = build_package(project, release, sources=[_sheet(revision)])
    new = build_package(project, release, label="v2", sources=[_sheet(revision, 1)])
    coordinator = make_context(Role.WORKSPACE_ADMIN, platform_admin=False)
    async with build_api(coordinator, settings=_settings()) as api:
        await _upload(api, project, old)
        latest = await _upload(api, project, new)
        listed = (await api.get(_url(project.id, "source-sheets"))).json()["sheets"]
        assert [item["page_index"] for item in listed] == [1]
        assert (await api.get(_sheet_url(project.id, revision))).status_code == 404

        withdrawn = await api.post(
            _url(project.id, f"calc-versions/{latest.json()['id']}/withdraw")
        )
        assert withdrawn.status_code == 200
        assert (await api.get(_url(project.id, "source-sheets"))).json() == {"sheets": []}
        assert (await api.get(_sheet_url(project.id, revision, 1))).status_code == 404


async def test_sheets_are_closed_by_the_flag_and_by_workspace(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    second_workspace: Workspace,
) -> None:
    project, release = await _project_with_release(db_session)
    revision = await _revision(db_session, project)
    async with build_api(make_context(), settings=_settings()) as api:
        await _upload(api, project, build_package(project, release, sources=[_sheet(revision)]))
    paths = (_url(project.id, "source-sheets"), _sheet_url(project.id, revision))
    off = clean_settings(environment="test", feature_flags="cad.export=true")
    async with build_api(make_context(), settings=off) as api:
        for path in paths:
            response = await api.get(path)
            assert response.status_code == 403
            assert response.json()["detail"]["code"] == "FEATURE_DISABLED"
    stranger = make_context(
        Role.WORKSPACE_ADMIN, platform_admin=False, workspace_id=second_workspace.id
    )
    async with build_api(stranger, settings=_settings()) as api:
        for path in paths:
            assert (await api.get(path)).status_code == 404


# --------------------------------------------------------------------------- пределы и отбор


async def _uploaded_sheet(
    session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    *,
    view: dict[str, Any],
    places: list[dict[str, Any]],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Загружает пакет с одним листом; возвращает ответ загрузки и расчёт открытого листа."""
    project, release = await _project_with_release(session)
    revision = await _revision(session, project)
    data = build_package(project, release, view=view, sources=[_sheet(revision, places=places)])
    async with build_api(make_context(), settings=_settings()) as api:
        created = await _upload(api, project, data)
        assert created.status_code == 201, created.text
        body = (await api.get(_sheet_url(project.id, revision))).json()
    (calc,) = body["calcs"]
    return created.json(), calc


async def test_sheet_object_limit_counts_every_place(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert MAX_SOURCE_SHEET_OBJECTS == 50_000
    monkeypatch.setattr(tender_calc_import, "MAX_SOURCE_SHEET_OBJECTS", 5)
    project, release = await _project_with_release(db_session)
    revision = await _revision(db_session, project)
    # Вид - линия и элемент: два плана проходят (4), три - нет (6).
    three = _sheet(revision, places=[_place(), _place(), _place()])
    two = _sheet(revision, places=[_place(), _place()])
    async with build_api(make_context(), settings=_settings()) as api:
        refused = await _upload(api, project, build_package(project, release, sources=[three]))
        accepted = await _upload(api, project, build_package(project, release, sources=[two]))
    assert refused.status_code == 422 and accepted.status_code == 201, accepted.text
    (violation,) = refused.json()["detail"]["violations"]
    assert violation["code"] == "TENDER_PACKAGE_INVALID"
    assert violation["path"] == "sources.json: sheets[0].places"
    assert "6" in violation["message"]


def test_repeated_ids_stay_unique_and_short() -> None:
    used: set[str] = set()
    counters: dict[str, int] = {}
    long = "x" * 128
    ids = ["X#2", "X", "X", "X", "X#2", long, long, "x" * 127 + "y", "x" * 127 + "y"]
    result = [tender_sources._unique_id(item, used, counters) for item in ids]
    assert result[:5] == ["X#2", "X", "X#3", "X#4", "X#2#2"]
    assert len(set(result)) == len(ids)
    assert max(len(item) for item in result) == 128


async def test_sheet_geometry_is_built_outside_the_event_loop(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    threads: list[int] = []
    original = tender_sources._sheet_geometry

    def spy(
        places: Sequence[CalcSourcePlace],
        files: dict[str, CalcViewFile],
        mm_per_pt: float,
        renames: tender_sources.ProductRenames,
    ) -> tuple[list[CalcPolyline], list[CalcElement]]:
        threads.append(threading.get_ident())
        return original(places, files, mm_per_pt, renames)

    monkeypatch.setattr(tender_sources, "_sheet_geometry", spy)
    await _uploaded_sheet(db_session, build_api, view=_view(), places=[_place()])
    assert threads and threading.get_ident() not in threads


@pytest.mark.parametrize(
    "patch",
    [
        {"max_mm": math.nan},
        {"max_mm": math.inf},
        {"mm_from_pt": [math.inf, 0, 0, 0, -35, 0]},
        {"mm_from_pt": [35, 0, math.nan, 0, -35, 0]},
        {"mm_from_pt": [0.05, 0, 0, 0, -0.05, 0]},
        {"mm_from_pt": [20000, 0, 0, 0, -20000, 0]},
        {"mm_from_pt": [1e300, 0, 0, 0, -1e300, 0]},
        {"mm_from_pt": [1e300, 0, 0, 0, -1e-300, 0]},
        {"mm_from_pt": [35, 0, 2e9, 0, -35, 0]},
        {"mm_from_pt": [35, 0, 0, 0, -35, -2e9]},
        {"area_pt": [-1, 0, 10, 10]},
        {"area_pt": [0, 0, 20001, 10]},
        {"area_pt": [0, 0, math.inf, 10]},
    ],
)
async def test_numbers_out_of_range_are_refused(
    db_session: AsyncSession, build_api: Callable[..., AsyncClient], patch: dict[str, Any]
) -> None:
    project, release = await _project_with_release(db_session)
    revision = await _revision(db_session, project)
    sheet = _sheet(revision, places=[_place(**patch)])
    async with build_api(make_context(), settings=_settings()) as api:
        response = await _upload(api, project, build_package(project, release, sources=[sheet]))
    assert response.status_code == 422, response.text
    assert set(_codes(response)) == {"TENDER_PACKAGE_INVALID"}


async def test_lines_are_taken_by_segments(
    db_session: AsyncSession, build_api: Callable[..., AsyncClient]
) -> None:
    base = _view()
    line = base["polylines"][0]
    pts = {
        # Обе вершины снаружи, отрезок идёт через план.
        "through": [_view_point(10, 200), _view_point(900, 200)],
        # Вертикальный подъём внутри плана и снаружи.
        "riser": [_view_point(100, 100, 0), _view_point(100, 100, 3000)],
        "riser-out": [_view_point(700, 100, 0), _view_point(700, 100, 3000)],
        # Мимо угла: габарит пересекается с планом, сам отрезок - нет.
        "corner": [_view_point(400, 600), _view_point(700, 300)],
    }
    view = {**base, "polylines": [{**line, "id": key, "pts": value} for key, value in pts.items()]}
    _created, calc = await _uploaded_sheet(db_session, build_api, view=view, places=[_place()])
    assert [item["id"] for item in calc["polylines"]] == ["through", "riser"]
    assert _close(calc["polylines"][0]["pts"][0], _sheet_point(10, 200))


async def test_place_accuracy_is_checked_like_the_fit(
    db_session: AsyncSession, build_api: Callable[..., AsyncClient]
) -> None:
    project, release = await _project_with_release(db_session)
    revision = await _revision(db_session, project)
    bad = _sheet(revision, places=[_place(max_mm=501)])
    rough = _sheet(revision, places=[_place(max_mm=120), _place(max_mm=480), _place(max_mm=100)])
    async with build_api(make_context(), settings=_settings()) as api:
        refused = await _upload(api, project, build_package(project, release, sources=[bad]))
        created = await _upload(api, project, build_package(project, release, sources=[rough]))
        detail = (await api.get(_url(project.id, f"calc-versions/{created.json()['id']}"))).json()
    assert refused.status_code == 422 and _codes(refused) == ["TENDER_FIT_TOO_LARGE"]
    (warning,) = detail["warnings"]
    assert warning["code"] == "source_fit_over_100" and "480" in warning["message"]


async def test_place_floors_must_belong_to_the_view(
    db_session: AsyncSession, build_api: Callable[..., AsyncClient]
) -> None:
    project, release = await _project_with_release(db_session)
    revision = await _revision(db_session, project)
    foreign = _sheet(revision, places=[_place(floors=["4", "9"])])
    async with build_api(make_context(), settings=_settings()) as api:
        refused = await _upload(api, project, build_package(project, release, sources=[foreign]))
        # Этажи вида не заданы - проверять не с чем.
        accepted = await _upload(
            api,
            project,
            build_package(project, release, view={**_view_file(), "floors": []}, sources=[foreign]),
        )
    assert refused.status_code == 422 and accepted.status_code == 201, accepted.text
    (violation,) = refused.json()["detail"]["violations"]
    assert violation["path"] == "sources.json: sheets[0].places[0].floors"
    assert violation["code"] == "TENDER_PACKAGE_INVALID"


@pytest.mark.parametrize(
    ("turn", "swapped"),
    [(0, False), (40, False), (50, True), (90, True), (180, False), (270, True)],
)
async def test_element_box_follows_the_turn_of_the_plan(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    turn: int,
    swapped: bool,
) -> None:
    angle = math.radians(turn)
    matrix = [
        SCALE * math.cos(angle),
        SCALE * math.sin(angle),
        0,
        SCALE * math.sin(angle),
        -SCALE * math.cos(angle),
        0,
    ]
    a, b, _c, d, e, _f = matrix
    element = _view_file()["elements"][0]
    pos = [round(a * 100 + b * 100), round(d * 100 + e * 100), 0]
    view = {
        **_view_file(),
        "polylines": [],
        "elements": [
            {**element, "pos": pos},
            {**element, "id": "no-length", "pos": pos, "length_mm": None},
        ],
    }
    _created, calc = await _uploaded_sheet(
        db_session, build_api, view=view, places=[_place(mm_from_pt=matrix)]
    )
    sizes = [(item["w_mm"], item["length_mm"]) for item in calc["elements"]]
    assert sizes == ([(300, 1500), (None, 1500)] if swapped else [(1500, 300), (1500, None)])


async def test_only_versions_with_the_sheet_are_loaded(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
) -> None:
    project, release = await _project_with_release(db_session)
    revision = await _revision(db_session, project)
    async with build_api(make_context(), settings=_settings()) as api:
        wanted = await _upload(
            api, project, build_package(project, release, sources=[_sheet(revision)])
        )
        await _upload(
            api,
            project,
            build_package(
                project,
                release,
                system="water_supply",
                title="Водоснабжение",
                sources=[_sheet(revision, 1)],
            ),
        )
    loaded: list[uuid.UUID] = []

    def remember(version: TenderCalcVersion, _context: object) -> None:
        loaded.append(version.id)

    db_session.expunge_all()
    event.listen(TenderCalcVersion, "load", remember)
    try:
        found = await tender_sources.source_sheet(
            db_session,
            fake_storage,
            workspace_id=DEV_WORKSPACE_ID,
            project_id=project.id,
            revision_id=revision,
            page_index=0,
        )
    finally:
        event.remove(TenderCalcVersion, "load", remember)
    assert found is not None
    assert loaded == [uuid.UUID(wanted.json()["id"])]


async def test_storage_failure_during_import_removes_written_files(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project, release = await _project_with_release(db_session)
    revision = await _revision(db_session, project)
    original = fake_storage.put_bytes

    async def failing(key: str, data: bytes, *, content_type: str) -> object:
        if key.endswith(f"/sources/{revision}_1.json"):
            raise StorageUnavailableError("down")
        return await original(key, data, content_type=content_type)

    monkeypatch.setattr(fake_storage, "put_bytes", failing)
    sheets = [_sheet(revision), _sheet(revision, 1)]
    async with build_api(make_context(), settings=_settings()) as api:
        response = await _upload(api, project, build_package(project, release, sources=sheets))
    assert response.status_code == 503, response.text
    assert not fake_storage.objects
    assert any(key.endswith(f"/sources/{revision}_0.json") for key in fake_storage.deleted)
    assert (await db_session.execute(select(TenderCalcVersion))).scalars().all() == []


async def test_open_sheet_answers_503_without_storage(
    db_session: AsyncSession,
    build_api: Callable[..., AsyncClient],
    fake_storage: FakeObjectStorage,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    project, release = await _project_with_release(db_session)
    revision = await _revision(db_session, project)

    async def failing(key: str) -> AsyncIterator[bytes]:
        raise StorageUnavailableError(key)
        yield b""

    async with build_api(make_context(), settings=_settings()) as api:
        await _upload(api, project, build_package(project, release, sources=[_sheet(revision)]))
        monkeypatch.setattr(fake_storage, "iter_stream", failing)
        response = await api.get(_sheet_url(project.id, revision))
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "STORAGE_UNAVAILABLE"


async def test_view_key_of_a_place_ignores_case(
    db_session: AsyncSession, build_api: Callable[..., AsyncClient]
) -> None:
    project, release = await _project_with_release(db_session)
    revision = await _revision(db_session, project)
    key = "abcdefab-cdef-abcd-efab-cdefabcdefab:0:1"
    release.views = [*release.views, {**release.views[0], "key": key}]
    await db_session.commit()
    sheet = _sheet(revision, places=[_place(view_key=key.upper())])
    data = build_package(project, release, view={**_view(), "view_key": key}, sources=[sheet])
    async with build_api(make_context(), settings=_settings()) as api:
        created = await _upload(api, project, data)
        assert created.status_code == 201, created.text
        response = await api.get(_sheet_url(project.id, revision))
    assert response.status_code == 200, response.text
    assert [item["id"] for item in response.json()["calcs"][0]["elements"]] == ["KV-1", "edge"]


async def test_two_calcs_with_different_plan_scales_share_the_sheet_frame(
    db_session: AsyncSession, build_api: Callable[..., AsyncClient]
) -> None:
    project, release = await _project_with_release(db_session)
    revision = await _revision(db_session, project)
    element = _view_file()["elements"][0]

    def view(scale: float) -> dict[str, Any]:
        pos = [round(100 * scale), round(-100 * scale), 0]
        return {**_view_file(), "polylines": [], "elements": [{**element, "pos": pos}]}

    def sheet(scale: float) -> dict[str, Any]:
        return _sheet(revision, places=[_place(mm_from_pt=[scale, 0, 0, 0, -scale, 0])])

    async with build_api(make_context(), settings=_settings()) as api:
        for system, scale in (("heating", SCALE), ("water_supply", 2 * SCALE)):
            data = build_package(
                project,
                release,
                system=system,
                title=system,
                view=view(scale),
                sources=[sheet(scale)],
            )
            response = await _upload(api, project, data)
            assert response.status_code == 201, response.text
        body = (await api.get(_sheet_url(project.id, revision))).json()
    assert body["mm_per_pt"] == pytest.approx(1.5 * SCALE)
    expected = [round(100 * 1.5 * SCALE), round(-100 * 1.5 * SCALE), 0]
    assert len(body["calcs"]) == 2
    for calc in body["calcs"]:
        assert _close(calc["elements"][0]["pos"], expected)


async def test_sheet_returns_products_once_and_turns_tray_and_support(
    db_session: AsyncSession, build_api: Callable[..., AsyncClient]
) -> None:
    project, release = await _project_with_release(db_session)
    revision = await _revision(db_session, project)
    view = _view()
    product = {
        "key": "tray",
        "form": "tray_ladder",
        "title": "Лоток",
        "basis": "project",
        "source": "ИОС1",
    }
    view["products"] = [product]
    axis = view["elements"][0]["axis"]
    view["polylines"][0].update(product="tray", up=axis)
    view["elements"][0].update(type="support", product="tray", w_mm=400, length_mm=None)
    # План повёрнут на 90°: у прибора стороны меняются местами, у опоры - нет.
    turned = [0.0, SCALE, 0.0, SCALE, 0.0, 0.0]
    view["elements"].append(
        {**view["elements"][0], "id": "S-90", "pos": [round(SCALE * 100), round(SCALE * 100), 0]}
    )
    sheet = _sheet(revision, places=[_place(), _place("Фрагмент", mm_from_pt=turned)])
    data = build_package(project, release, view=view, sources=[sheet])
    async with build_api(make_context(), settings=_settings()) as api:
        created = await _upload(api, project, data)
        assert created.status_code == 201, created.text
        response = await api.get(_sheet_url(project.id, revision))
    assert response.status_code == 200, response.text
    (calc,) = response.json()["calcs"]
    assert [item["key"] for item in calc["products"]] == ["tray"]
    assert _close(calc["polylines"][0]["up"], [1000, 0, 0])
    supports = [item for item in calc["elements"] if item["type"] == "support"]
    assert supports and all((i["w_mm"], i["length_mm"]) == (400, None) for i in supports)
    assert any(item["id"].startswith("S-90") for item in supports)


def test_sheet_products_rename_conflicting_keys_and_their_references() -> None:
    def file(title: str) -> CalcViewFile:
        product = {"form": "other", "title": title, "basis": "norm", "source": "СП"}
        base = _view_file()
        line = {
            **base["polylines"][0],
            "pts": [_view_point(100, 100), _view_point(200, 100)],
            "floors": None,
            "product": "tray",
            "cover": "tray",
            "clip": "tray",
            "contents": [{"product": "tray", "count": 1}],
            "joints": [{"at": 0, "product": "tray"}],
        }
        element = {**base["elements"][0], "pos": _view_point(150, 120), "product": "tray"}
        return CalcViewFile.model_validate(
            {
                **base,
                "products": [{**product, "key": "tray"}],
                "polylines": [line],
                "elements": [element],
            }
        )

    views = [VIEW_KEY, f"{VIEW_KEY}0", f"{VIEW_KEY}1"]
    places = [CalcSourcePlace.model_validate(_place(view_key=key)) for key in views]
    # Третий вид повторяет второй: изделие то же, что уже переименованное.
    files = {views[0]: file("первый"), views[1]: file("второй"), views[2]: file("второй")}
    products, renames = tender_sources._sheet_products(places, files)
    assert [(p.key, p.title) for p in products] == [("tray", "первый"), ("tray.2", "второй")]
    lines, elements = tender_sources._sheet_geometry(places, files, SCALE, renames)
    refs = [
        {line.product, line.cover, line.clip, line.contents[0].product, line.joints[0].product}
        for line in lines
    ]
    assert refs == [{"tray"}, {"tray.2"}, {"tray.2"}]
    assert [element.product for element in elements] == ["tray", "tray.2", "tray.2"]
