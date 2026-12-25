"""Правило состояния листа CAD: таблица случаев по всем ветвям (`cad_sheet_state`)."""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from app.contracts.cad_pipeline import CadPipelineSheetRead
from app.services.cad_sheet_state import SheetState, sheet_state
from tests.test_cad_queue import BASE


def stage(
    status: str = "succeeded",
    result_status: str | None = None,
    **fields: Any,
) -> dict[str, Any]:
    return {
        "job_id": str(uuid.uuid4()),
        "job_type": "cad_walls",
        "status": status,
        "progress": None,
        "stage": None,
        "result_status": result_status,
        "error_code": None,
        "created_at": BASE.isoformat(),
        "finished_at": None,
        **fields,
    }


def view(**fields: Any) -> dict[str, Any]:
    """Готовый вид: конструкции и зоны посчитаны, человек одобрил, трассы не запускались."""
    return {
        "page": 0,
        "view": 0,
        "has_dxf": True,
        "walls": stage(),
        "zones": stage(),
        "zones_count": 2,
        "approved": True,
        "routes": None,
        "routes_accepted": False,
        "floor3d": None,
        **fields,
    }


def sheet(*views: dict[str, Any], **fields: Any) -> CadPipelineSheetRead:
    return CadPipelineSheetRead.model_validate(
        {
            "page_index": 0,
            "page_label": None,
            "title": None,
            "is_plan": True,
            "calibrated": False,
            "convert": stage(result_status="completed_requires_review"),
            "scale_source": None,
            "views": list(views) if views else [view()],
            "state": "idle",
            **fields,
        }
    )


CASES: list[tuple[str, CadPipelineSheetRead, SheetState]] = [
    ("трассы не запущены", sheet(), "done"),
    ("калибровка не мешает", sheet(calibrated=True), "done"),
    ("трассы приняты", sheet(view(routes=stage(), routes_accepted=True)), "done"),
    ("3D DXF отказал", sheet(view(floor3d=stage("failed"))), "done"),
    ("3D DXF идёт", sheet(view(floor3d=stage("running"))), "done"),
    ("зоны человека без задания", sheet(view(zones=None)), "done"),
    (
        "вид без DXF не считается",
        sheet(view(), view(view=1, has_dxf=False, walls=None, zones=None, approved=False)),
        "done",
    ),
    (
        "отказ обновления готовый лист не роняет",
        sheet(update=stage("failed")),
        "done",
    ),
    ("преобразование в очереди", sheet(convert=stage("queued")), "running"),
    ("конструкции идут", sheet(view(walls=stage("running"))), "running"),
    ("зоны в очереди", sheet(view(zones=stage("queued"))), "running"),
    ("трассы идут", sheet(view(routes=stage("running"))), "running"),
    ("обновление в очереди", sheet(update=stage("queued")), "running"),
    ("обновление идёт", sheet(update=stage("running")), "running"),
    (
        "идущее важнее отказа",
        sheet(view(walls=stage("failed"), zones=stage("running"))),
        "running",
    ),
    ("преобразование отказало", sheet(convert=stage("failed"), views=[]), "failed"),
    ("конструкции отменены", sheet(view(walls=stage("cancelled"))), "failed"),
    ("итог конструкций failed", sheet(view(walls=stage(result_status="failed"))), "failed"),
    ("зоны отказали", sheet(view(zones=stage("failed"), zones_count=0)), "failed"),
    (
        "зон на чертеже не нашлось",
        sheet(view(zones=stage("failed", error_code="CAD_MEP_NOT_BUILT"), zones_count=0)),
        "done",
    ),
    ("зоны отказали, разметил человек", sheet(view(zones=stage("failed"))), "done"),
    ("трассы отказали", sheet(view(routes=stage("failed"))), "failed"),
    (
        "отказ важнее нехватки",
        sheet(view(walls=None, zones=stage("failed"), zones_count=0)),
        "failed",
    ),
    (
        "DXF не выпущен (no_cad)",
        sheet(
            view(has_dxf=False, walls=None, zones=None),
            convert=stage(result_status="no_cad_review_required"),
        ),
        "failed",
    ),
    (
        "у листа нет видов с DXF",
        sheet(view(has_dxf=False, walls=None, zones=None)),
        "failed",
    ),
    ("видов нет", sheet(views=[]), "failed"),
    ("преобразования нет", sheet(convert=None, views=[]), "idle"),
    ("конструкций нет", sheet(view(walls=None)), "idle"),
    ("у второго вида нет конструкций", sheet(view(), view(view=1, walls=None)), "idle"),
    ("зон нет", sheet(view(zones=None, zones_count=0)), "idle"),
    ("нехватка важнее проверки", sheet(view(walls=None, approved=False)), "idle"),
    (
        "порог качества конструкций",
        sheet(view(walls=stage(quality_status="review"))),
        "review",
    ),
    (
        "порог качества, зон нет, вид одобрен",
        sheet(view(walls=stage(quality_status="review"), zones_count=0)),
        "done",
    ),
    (
        "порог качества, зон на чертеже не нашлось, вид одобрен",
        sheet(
            view(
                walls=stage(quality_status="review"),
                zones=stage("failed", error_code="CAD_MEP_NOT_BUILT"),
                zones_count=0,
            )
        ),
        "done",
    ),
    (
        "порог качества, зон нет, вид не одобрен",
        sheet(view(walls=stage(quality_status="review"), zones_count=0, approved=False)),
        "review",
    ),
    (
        "порог качества, зон нет, вид одобрен, но есть открытое замечание",
        sheet(view(walls=stage(quality_status="review"), zones_count=0, open_remarks=1)),
        "review",
    ),
    (
        "порог качества, зон нет, второй вид не одобрен",
        sheet(
            view(walls=stage(quality_status="review"), zones_count=0),
            view(view=1, zones_count=0, approved=False),
        ),
        "review",
    ),
    (
        "зон нет, трассы не приняты",
        sheet(view(walls=stage(quality_status="review"), zones_count=0, routes=stage())),
        "review",
    ),
    ("вид не одобрен", sheet(view(approved=False)), "review"),
    ("второй вид не одобрен", sheet(view(), view(view=1, approved=False)), "review"),
    ("трассы не приняты", sheet(view(routes=stage())), "review"),
]


@pytest.mark.parametrize(
    ("given", "expected"),
    [(given, expected) for _name, given, expected in CASES],
    ids=[name for name, _given, _expected in CASES],
)
def test_sheet_state(given: CadPipelineSheetRead, expected: SheetState) -> None:
    assert sheet_state(given) == expected
