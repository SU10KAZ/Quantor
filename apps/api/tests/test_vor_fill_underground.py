"""Подземная гидроизоляция в «Объёмах», сверке с ВОР и выгрузке (ADR-0073)."""

from __future__ import annotations

import re
import uuid
from datetime import datetime
from io import BytesIO
from typing import Any, get_args

import pytest
from openpyxl import load_workbook
from sqlalchemy import update

from app.api.v1.cad_vor_fill import _object_kind
from app.cad_worker.ai_vor_map import package_object
from app.contracts.cad_underground import PartKind, UndergroundWarningCode
from app.contracts.cad_vor import GROUP_KEY_PATTERN
from app.contracts.vor_fill import VorObjectRead
from app.models import Document
from app.services import project_volumes, vor_fill
from app.services import vor_fill_underground as service
from tests.cad_waterproofing_support import MEMBRANE
from tests.conftest import FakeObjectStorage
from tests.doc_questions_support import add_pdf
from tests.test_cad_qa import calibrate
from tests.test_cad_queue import queue_settings
from tests.test_cad_underground_api import (
    CONTOUR,
    EDGE,
    SLAB_M2,
    Underground,
    site,  # noqa: F401
)
from tests.test_cad_volumes import compute_volumes, volumes_stale
from tests.test_cad_vor_api import _upload
from tests.test_cad_vor_import import workbook_bytes

SLAB = {"kind": "slab"}
EDGE_M2 = 42.0


async def _fill(site: Underground) -> dict[str, Any]:  # noqa: F811
    response = await site.api.get(f"/api/v1/projects/{site.project_id}/vor/fill")
    assert response.status_code == 200, response.text
    body: dict[str, Any] = response.json()
    return body


def _rows(body: dict[str, Any]) -> list[dict[str, Any]]:
    return [obj for obj in body["objects"] if obj["kind"] == "underground"]


def _area(row: dict[str, Any]) -> float:
    (one,) = row["quantities"]
    assert one["unit"] == "m2"
    return float(one["value"])


async def _slab_with_edges(site: Underground, template_id: str) -> None:  # noqa: F811
    """Плита с краями по всему контуру; стен нет."""
    await site.add(SLAB, template_id=template_id)
    await site.add(EDGE, [*CONTOUR, CONTOUR[0]], template_id=template_id)


def test_every_kind_and_warning_is_known() -> None:
    assert set(service.WARNING_TEXTS) == set(get_args(UndergroundWarningCode))
    for kind in get_args(PartKind):
        key = f"underground|{kind}|0123456789"
        assert re.match(GROUP_KEY_PATTERN, key), key
        assert vor_fill.is_fill_key(key) and _object_kind(key) == "underground"
    for wrong in ("underground|roof|0123456789", "underground|slab|xyz", "underground|0123456789"):
        assert not re.match(GROUP_KEY_PATTERN, wrong), wrong


async def test_object_without_parts_is_silent(site: Underground) -> None:  # noqa: F811
    before = await _fill(site)
    await site.template()
    body = await _fill(site)
    assert body == before and _rows(body) == []
    assert "underground" not in {row["kind"] for row in body["unavailable"]}
    assert not any("одземн" in text for text in body["warnings"])


async def test_basis_and_kind_are_separate_rows(site: Underground) -> None:  # noqa: F811
    state = await site.template(coats=2)
    await site.add(SLAB, template_id=state)
    await site.add(EDGE, CONTOUR[:2], template_id=state)
    await site.add(EDGE, CONTOUR[2:], template_id=state, assumption=True)
    body = await _fill(site)
    rows = {row["title"].split(":")[0]: row for row in _rows(body)}
    assert set(rows) == {
        "Подземная часть, низ плиты (требование ПД)",
        "Подземная часть, края плиты (требование ПД)",
        "Подземная часть, края плиты (допущение)",
    }
    slab = rows["Подземная часть, низ плиты (требование ПД)"]
    # Слоёв два - площадь одна.
    assert "2 слоя" in slab["title"] and _area(slab) == pytest.approx(SLAB_M2, abs=0.01)
    assumed = rows["Подземная часть, края плиты (допущение)"]
    assert _area(assumed) == pytest.approx(EDGE_M2, abs=0.01)
    assert assumed["note"] == "допущение: 42,00 м², частей: 1"
    # Лист - без задания CAD и вида.
    assert slab["sources"] == [
        {
            "label": "Подземная часть.pdf · лист 1",
            "revision_id": site.revision_id,
            "job_id": None,
            "page_index": 0,
            "view": None,
            "note": None,
            "sheet_id": slab["sources"][0]["sheet_id"],
            "state": "done",
            "floors": [],
        }
    ]
    # Стены не проведены: неполны все строки, причина названа.
    assert all(row["incomplete"] for row in rows.values())
    assert any("не проведены стены" in text for text in body["warnings"])


async def test_unaccepted_part_gives_only_a_reason(site: Underground) -> None:  # noqa: F811
    state = await site.template()
    await site.add(SLAB, template_id=state, decision=None)
    body = await _fill(site)
    assert _rows(body) == []
    (reason,) = [row["reason"] for row in body["unavailable"] if row["kind"] == "underground"]
    assert "не приняты" in reason
    texts = [text for text in body["warnings"] if text.startswith("Подземная")]
    assert any("не проверены" in text and "(частей: 1)" in text for text in texts)
    assert not any("м²" in text for text in texts)


async def test_document_out_of_calc_takes_its_parts_away(site: Underground) -> None:  # noqa: F811
    state = await site.template()
    await _slab_with_edges(site, state)
    assert len(_rows(await _fill(site))) == 2
    await site.session.execute(
        update(Document)
        .where(Document.project_id == uuid.UUID(site.project_id))
        .values(include_in_calc_override=False)
    )
    await site.session.commit()
    body = await _fill(site)
    assert _rows(body) == [] and not any("одземн" in text for text in body["warnings"])
    assert any("убран из расчёта" in t and t.endswith(": 2") for t in body["skipped_sheets"])
    assert any(row["kind"] == "underground" for row in body["unavailable"])


async def test_rest_is_measured_again_without_an_excluded_document(
    site: Underground,  # noqa: F811
    fake_storage: FakeObjectStorage,
) -> None:
    """Стык с убранным листом не режет, а его края больше не закрывают контур плиты."""
    other = await add_pdf(site.session, fake_storage, site.project_id, "Узлы.pdf")
    await calibrate(site.session, str(other.id))
    state = await site.template()
    await site.add(SLAB, template_id=state)
    ring = [*CONTOUR, CONTOUR[0]]
    sheet = {"revision_id": str(other.id), "page_index": 0}
    await site.add(EDGE, ring, template_id=state, sheet=sheet)
    line = [[0.4, 0.1], [0.4, 0.9]]
    here = {"revision_id": site.revision_id, "page_index": 0, "line": line}
    joint = {"mode": "cut", "first": here, "second": sheet | {"line": line}, "keep": [0.2, 0.2]}
    response = await site.send("put", "settings", {"joints": [joint]})
    assert response.status_code == 200, response.text

    def slab(body: dict[str, Any]) -> float:
        (row,) = [row for row in _rows(body) if "низ плиты" in row["title"]]
        return _area(row)

    assert slab(await _fill(site)) == pytest.approx(SLAB_M2 * 0.6, abs=0.01)
    await site.session.execute(
        update(Document)
        .where(Document.id == other.document_id)
        .values(include_in_calc_override=False)
    )
    await site.session.commit()
    body = await _fill(site)
    (row,) = _rows(body)
    assert slab(body) == pytest.approx(SLAB_M2, abs=0.01) and row["incomplete"]
    (gap,) = [text for text in body["warnings"] if "не проведены края" in text]
    assert "(" in gap and any(t.startswith("Узлы.pdf · лист 1") for t in body["skipped_sheets"])


async def test_each_waterproofing_gets_its_own_row_of_the_vor(
    site: Underground,  # noqa: F811
) -> None:
    await site.add(SLAB, template_id=await site.template())
    (row,) = _rows(await _fill(site))
    names = (
        "Гидроизоляция кровли",
        "Гидроизоляция санузлов",
        "Гидроизоляция фундаментной плиты",
    )
    lines: list[list[object]] = [
        ["Ведомость"],
        ["№ п/п", "Наименование работ", "Ед. изм.", "Кол-во"],
        *([n, name, "м2", 100] for n, name in enumerate(names, 1)),
    ]
    data = workbook_bytes({"Расчет": lines})
    assert (await _upload(site.api, site.project_id, data=data)).status_code in (200, 201)
    # ВОР загружен - количество Quantor прежнее.
    assert _rows(await _fill(site)) == [row]

    vor = f"/api/v1/projects/{site.project_id}/cad/vor"
    first: dict[str, Any] = {}
    for key, own in zip(
        ("roof|0123456789", "wet|0123456789", row["group_key"]), names, strict=True
    ):
        response = await site.api.get(f"{vor}/suggest", params={"group_key": key})
        assert response.status_code == 200, response.text
        found = response.json()
        assert found[0]["item"]["name"] == own and found[0]["score"] > found[1]["score"], key
        assert {one["item"]["name"] for one in found} == set(names), key
        first[key] = found[0]["item"]

    fill = f"/api/v1/projects/{site.project_id}/vor/fill"
    exported = (await site.api.post(f"{fill}/export")).json()
    file = await site.api.get(exported["download_url"])
    sheet = load_workbook(BytesIO(file.content))["Расчет"]
    (extra,) = [line for line in sheet.iter_rows(values_only=True) if line[1] == row["title"]]
    assert extra[2] == "м2" and extra[4] == _area(row)
    assert str(extra[6]).startswith("неполно") and row["note"] in str(extra[6])

    linked = await site.api.put(
        f"{vor}/links/{row['group_key']}",
        json={"vor_item_ids": [first[row["group_key"]]["id"]]},
    )
    assert linked.status_code == 200, linked.text
    (item,) = (await _fill(site))["items"]
    assert (item["status"], item["quantor_quantity"]) == ("differs", _area(row))
    assert item["sources"] == row["sources"] and item["incomplete"] is True

    packed = package_object(VorObjectRead.model_validate(row))
    assert packed["kind"] == "подземная гидроизоляция"


async def test_accepted_parts_need_no_accepted_sheet(site: Underground) -> None:  # noqa: F811
    """Лист под плитой никто не принимал: принята сама часть."""
    await site.add(SLAB, template_id=await site.template())
    (row,) = _rows(await _fill(site))
    assert row["split"]["accepted"] == row["quantities"] and row["split"]["review"] == []
    (source,) = row["sources"]
    assert source["state"] == "done" and source["view"] is None


async def test_volumes_group_and_staleness(site: Underground) -> None:  # noqa: F811
    project_id = uuid.UUID(site.project_id)

    async def now() -> datetime:
        await site.session.commit()
        return await project_volumes.current_moment(site.session)

    async def stale_after(moment: datetime) -> bool:
        await site.session.commit()
        return await project_volumes.changed_after(site.session, project_id, moment)

    state = await site.template()
    moment = await now()
    assert not await stale_after(moment)
    await site.add(SLAB, template_id=state)
    assert await stale_after(moment)
    moment = await now()
    assert not await stale_after(moment)
    response = await site.send("put", "settings", {"zero_abs_mm": 100_000})
    assert response.status_code == 200, response.text
    assert await stale_after(moment)

    objects = [VorObjectRead.model_validate(row) for row in _rows(await _fill(site))]

    def group(items: list[VorObjectRead]) -> Any:
        read = project_volumes.build_volumes(
            computed_at=moment,
            objects=items,
            sheets=[],
            unavailable=[],
            warnings=[],
            skipped_sheets=[],
        )
        return next(row for row in read.groups if row.kind == "underground")

    ready = group(objects)
    assert ready.quantities == [] and ready.incomplete and "не проверена" in ready.incomplete_reason
    assert ready.objects[0].quantities[0].value == pytest.approx(SLAB_M2, abs=0.01)
    assert group([]).unavailable == "подземная часть не обведена"
    assert MEMBRANE["work"] in ready.objects[0].title


async def test_removed_part_makes_volumes_stale(
    site: Underground,  # noqa: F811
    fake_storage: FakeObjectStorage,
) -> None:
    part = await site.add(SLAB, template_id=await site.template())
    url = await compute_volumes(
        site.api, site.session, fake_storage, queue_settings(), site.project_id
    )
    assert await volumes_stale(site.api, site.session, url) == (False, False)
    gone = await site.api.delete(
        f"{site.url}/parts/{part['id']}", params={"seen_sha256": (await site.read())["sha256"]}
    )
    assert gone.status_code == 200, gone.text
    assert await volumes_stale(site.api, site.session, url) == (True, False)
