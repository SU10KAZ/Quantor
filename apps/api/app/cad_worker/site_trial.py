"""Подготовка входов CAD-процесса и привязка диагностического слоя площадки."""

import hashlib
import json

from pydantic import TypeAdapter
from sqlalchemy.ext.asyncio import AsyncSession

from app.cad_worker import floor_sections
from app.contracts.cad_monolith import MonolithPagesFile
from app.contracts.cad_slab_preview import CadSiteProbeRead
from app.core.config import Settings
from app.services import cad_floor_axes, cad_mask_site, cad_site_trial, cad_slab_preview
from app.storage.base import ObjectStorage


async def prepare(
    session: AsyncSession,
    pub: floor_sections.Publication,
    layout: cad_mask_site.SiteLayout,
    document: MonolithPagesFile,
    plans: dict[str, cad_mask_site.PlanCheck],
    trials: list[cad_floor_axes.Trial],
    overlays: list[dict[str, object]],
) -> bytes:
    if layout.pdf != pub.revision.source_sha256 or layout.masks != pub.source.sha256:
        raise ValueError("Схема от другого тома")
    frames: dict[str, cad_mask_site.Projection] = {}
    site = cad_mask_site.assemble(layout, document, pub.revision.id, pub.source.job_id, frames)
    pages = {p.page: p for p in document.pages}
    views = {}
    for k, f in frames.items():
        number, roi = map(int, k.split("."))
        diag = pages[number].diagnostics
        (region,) = (r for r in diag.region_candidates if r.roi == roi)
        views[k] = {
            "size_pt": f.size_pt,
            "offset_mm": f.offset_mm,
            "mm_per_pt": f.mm_per_pt,
            "bounds": region.bounds_norm,
            "rotation": diag.rotation,
        }
    overrides: dict[str, object] = {}
    for trial in trials:
        check = trial.checks[0]
        if not check.neighbor:
            raise ValueError("Нет соседа пробы")
        overrides[check.current.view] = {
            "neighbor": check.neighbor.view,
            "top_mm": check.current.top_mm,
            "thickness_mm": check.current.thickness_mm,
            "parts_m": [trial.part],
            "changed": len(trial.openings.changed),
            "section": check.current.section_page,
        }
    overrides.update({str(z["view"]): z for z in overlays})
    offsets = {}
    for k, item in overrides.items():
        if not isinstance(item, dict) or k not in frames:
            raise ValueError("Проба не входит в общую схему")
        (row,) = (r for r in site.levels if r.slab_view == k)
        neighbor = str(item["neighbor"])
        ref = cad_floor_axes._reference(plans[neighbor], pub.frames[neighbor])
        local: dict[str, cad_mask_site.Projection] = {}
        cad_mask_site._view(pages[int(k.split(".")[0])], k, ref, local)
        if local[k].mm_per_pt != frames[k].mm_per_pt or row.grid != plans[k].grid:
            raise ValueError("Разные привязки вида")
        offsets[k] = [
            (a - b) / 1000 for a, b in zip(frames[k].offset_mm, local[k].offset_mm, strict=True)
        ]
    text = await cad_site_trial.recognition(
        session, pub.revision.id, {int(k.split(".")[0]) for k in frames}
    )
    return json.dumps(
        {
            "site": site.model_dump(mode="json"),
            "frames": views,
            "text": text,
            "overrides": overrides,
            "offsets": offsets,
        },
        allow_nan=False,
        sort_keys=True,
        ensure_ascii=False,
    ).encode()


async def generate(
    session: AsyncSession,
    storage: ObjectStorage,
    settings: Settings,
    pub: floor_sections.Publication,
    raw: bytes,
    document: MonolithPagesFile,
    plans: dict[str, cad_mask_site.PlanCheck],
    trials: list[cad_floor_axes.Trial],
    overlays: list[dict[str, object]],
    store: bool,
) -> cad_site_trial.TrialFile:
    path = cad_mask_site.layout_key(pub.project, pub.revision.id, pub.source.job_id)
    layout = cad_mask_site.SiteLayout.model_validate_json(
        await cad_slab_preview._bytes(storage, path, 256 * 1024)
    )
    payload = await prepare(session, pub, layout, document, plans, trials, overlays)
    scanned = await floor_sections.scan_pdf(settings, storage, pub.revision, raw, site=payload)
    views = TypeAdapter(dict[str, CadSiteProbeRead]).validate_json(scanned)
    result = cad_site_trial.TrialFile(
        revision=pub.revision.id,
        publication=pub.source.job_id,
        pdf=layout.pdf,
        masks=layout.masks,
        layout=cad_site_trial.layout_digest(layout),
        inputs=hashlib.sha256(payload).hexdigest(),
        views=views,
    )
    site = cad_mask_site.assemble(layout, document, pub.revision.id, pub.source.job_id)
    trial = result.bind(site, layout)
    encoded = result.model_dump_json().encode()
    if len(encoded) > cad_site_trial.MAX_BYTES:
        raise ValueError("Слишком большой слой проверки")
    if store:
        await storage.put_bytes(
            cad_site_trial.key(pub.project, site),
            encoded,
            content_type="application/json",
            metadata={"sha256": trial.sha256},
        )
        if await cad_site_trial.read(storage, pub.project, site, layout) != trial:
            raise ValueError("Слой проверки не совпадает с сохранённым")
    return result
