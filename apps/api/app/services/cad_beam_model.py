"""Привязка независимого генератора CAD_engine к неизменяемому срезу тома."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import socket
import struct
import tempfile
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from app.contracts.cad_monolith import MonolithPagesFile
from app.contracts.cad_slab_preview import (
    CadSheetBeamRead,
    CadSheetFloorRead,
    CadSheetVerticalRead,
    SheetFrame,
)
from app.models import DocumentRevision
from app.services.cad_sheet_axes import Seat, SheetView
from app.services.cad_sheet_bodies import Parts
from app.storage.base import ObjectStorage


class _Floor(BaseModel):
    view: str
    top: int
    beams: list[CadSheetBeamRead]
    slab: Parts
    deduction: float = Field(ge=0, allow_inf_nan=False)


class _Output(BaseModel):
    schema_id: Literal["cad_beams.output.v1"] = Field(alias="schema")
    version: Literal["cad_beams.v1"]
    floors: list[_Floor]


# Закрытый сокет исполнителя. В API нет ни движка, ни его зависимостей.
HEADER = struct.Struct("!64sQQ")
LIMIT = 64 * 1024 * 1024


@asynccontextmanager
async def source(
    storage: ObjectStorage, revision: DocumentRevision, document: MonolithPagesFile
) -> AsyncIterator[Path | None]:
    from app.services import cad_ops

    if not any(e.element_class == "beam" for p in document.pages for e in p.elements):
        yield None
        return
    if not os.environ.get("CAD_BEAMS_SOCKET"):
        # Старые локальные установки без генератора читают прежнюю ведомость.
        yield None
        return
    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp) / "source.pdf"
        await cad_ops._download(storage, revision.storage_key, target, revision.source_sha256)
        yield target


def _generate(payload: bytes, pdf: Path, sha: str) -> _Output:
    if len(payload) > LIMIT:
        raise ValueError("Слишком большой контур тома")
    with pdf.open("rb") as stream, socket.socket(socket.AF_UNIX) as client:
        if hashlib.file_digest(stream, "sha256").hexdigest() != sha:
            raise ValueError("Исходный PDF изменился")
        try:
            client.settimeout(105)
            client.connect(os.environ["CAD_BEAMS_SOCKET"])
            client.sendall(HEADER.pack(sha.encode(), len(payload), pdf.stat().st_size))
            client.sendall(payload)
            if client.recv(1) == b"P":
                stream.seek(0)
                client.sendfile(stream)
            with client.makefile("rb") as response:
                raw = response.read(LIMIT + 1)
        except OSError as exc:
            raise ValueError("Не удалось получить сечения балок") from exc
    if not raw or len(raw) > LIMIT:
        raise ValueError("Ошибка расчёта балок")
    return _Output.model_validate_json(raw)


def _input(
    floor: CadSheetFloorRead,
    view: SheetView,
    seat: Seat,
    rotation: int | None,
    shapes: dict[str, Parts],
) -> dict[str, object] | None:
    if len(floor.slabs) != 1 or seat.tear:
        return None
    slab = floor.slabs[0]
    if slab.repeated_m2 or slab.kind != "slab" or slab.top_mm != floor.top_mm:
        return None
    host = next(e for e in view.elements if f"{view.key}:{e.id}" == slab.shape)
    items = [
        {
            "id": e.id,
            "details": e.details,
            "polygons_pt": e.polygons_pt,
            "repeated": any(r.top_mm == floor.top_mm for r in view.plan.repeats.get(e.id, [])),
        }
        for e in view.elements
        if e.element_class == "beam"
    ]
    if not items:
        return None
    x, y = seat.shift
    u, v = seat.point((view.scale, 0.0))
    return {
        "view": view.key,
        "page": int(view.key.partition(".")[0]),
        "rotation": rotation,
        "mm_per_pt": view.scale,
        "top": slab.top_mm,
        "thickness": slab.thickness_mm,
        "volume_m3": slab.volume_m3,
        "slab": shapes[slab.shape],
        "supports_pt": [
            e.polygons_pt
            for e in view.elements
            if e.element_class in ("vertical", "column", "wall")
            and not e.details.get("outside_grid")
        ],
        "slab_pt": host.polygons_pt,
        "zones_pt": [
            e.polygons_pt for e in view.elements if e.element_class in ("zone", "unresolved_zone")
        ],
        "transform": [
            (u - x) / 1000,
            (v - y) / 1000,
            (v - y) / 1000,
            (x - u) / 1000,
            x / 1000,
            y / 1000,
        ],
        "items": items,
    }


def attach(
    document: MonolithPagesFile,
    pdf: Path,
    sha: str,
    views: list[SheetView],
    seats: dict[str, tuple[Seat, SheetFrame, str | None]],
    floors: list[CadSheetFloorRead],
    verticals: dict[str, list[CadSheetVerticalRead]],
    shapes: dict[str, Parts],
) -> None:
    lookup = {v.key: v for v in views}
    rotations = {p.page: p.diagnostics.rotation for p in document.pages}
    eligible: dict[tuple[str, int], CadSheetFloorRead] = {}
    frames = []
    for frame in sorted({f.frame for f in floors}):
        bodies: list[dict[str, object]] = []
        plans = []
        for f in floors:
            if f.frame != frame:
                continue
            if f.verticals:
                bodies.extend(
                    {"lo": f.top_mm, "hi": f.top_mm + v.height_mm, "polygons": v.polygons_m}
                    for v in verticals[f.verticals]
                )
            own = lookup[f.view]
            plan = _input(
                f, own, seats[f.view][0], rotations[int(f.view.partition(".")[0])], shapes
            )
            if plan:
                eligible[f.view, f.top_mm] = f
                plans.append(plan)
        if plans:
            frames.append({"floors": plans, "verticals": bodies})
    if not frames:
        return
    payload = json.dumps(
        {"schema": "cad_beams.input.v1", "frames": frames}, allow_nan=False
    ).encode()
    for row in _generate(payload, pdf, sha).floors:
        floor = eligible.pop((row.view, row.top), None)
        if not floor or not row.slab or not row.beams:
            raise ValueError("Неизвестный этаж")
        slab = floor.slabs[0]
        ids = {e.id for e in lookup[row.view].elements if e.element_class == "beam"}
        if any(
            (b.id not in ids and not re.fullmatch(r"pdf-cut-[0-9]{1,3}", b.id))
            or not b.polygons_m
            or b.top_mm - b.bottom_mm != b.height_mm
            for b in row.beams
        ):
            raise ValueError("Сечение балки не совпадает с контуром")
        if (
            row.deduction >= slab.volume_m3
            or row.deduction > math.fsum(b.volume_m3 for b in row.beams) + 1e-6
        ):
            raise ValueError("Некорректный вычет из объёма плиты")
        floor.beams = row.beams
        slab.beam_deduction_m3 = row.deduction
        slab.volume_m3 -= row.deduction
        slab.area_m2 -= row.deduction * 1000 / slab.thickness_mm
        slab.shape = f"{slab.shape}:net:{floor.top_mm}"
        slab.holes = sum(len(part) - 1 for part in row.slab)
        shapes[slab.shape] = row.slab
