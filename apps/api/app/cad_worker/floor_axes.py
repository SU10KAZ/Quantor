"""Проверка спорных осей исключённого плана на копии текущей сборки КР."""

import argparse
import asyncio
import hashlib
import json
from uuid import UUID

from pydantic import BaseModel, ConfigDict
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.cad_worker import floor_sections
from app.cad_worker.handler import CadError
from app.contracts.cad_monolith import MonolithPagesFile
from app.core.config import Settings, get_settings
from app.db.session import dispose_engine, get_session_factory
from app.errors import DomainError
from app.services import (
    cad_floor_axes,
    cad_floor_check,
    cad_floor_openings,
    cad_floor_sections,
    cad_floor_zones,
    cad_mask_import,
    cad_mask_site,
)
from app.storage import get_object_storage
from app.storage.base import ObjectNotFoundError, ObjectStorage, StorageUnavailableError


class Scan(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    centers: cad_floor_axes.Centers
    openings: cad_floor_openings.Evidence


async def inspect_gaps(
    session: AsyncSession,
    storage: ObjectStorage,
    settings: Settings,
    project_id: UUID,
    publication_id: UUID,
    targets: list[tuple[str, int]],
    *,
    layers: bool,
    preview: bool = False,
    site: bool = False,
    store_site: bool = False,
) -> dict[str, object]:
    if not 1 <= len(targets) <= 16 or len(set(targets)) != len(targets):
        raise ValueError("Нужно от 1 до 16 разных пропусков")
    plans: dict[str, cad_mask_site.PlanCheck] = {}
    pub = await floor_sections.active_publication(
        session, storage, settings, project_id, publication_id, plans
    )
    raw = await floor_sections.verified_masks(storage, pub.revision, pub.job, pub.source)
    slabs = None
    if pub.job.payload["stage_mode"] == "auto_masks":
        document = MonolithPagesFile.model_validate_json(raw)
    else:
        bundle = cad_mask_import.MaskSet.model_validate_json(raw)
        document, slabs = bundle.document, bundle.slabs
        if not slabs:
            raise ValueError("Нет среза плит")
    trials = []
    reports = []
    overlays = []
    for grid, floor in sorted(targets):
        await cad_floor_sections.supplement(
            storage, pub.project, pub.source, pub.data, pub.frames, grid
        )
        row = next(
            (r for r in pub.data.floors if r.grid == grid and abs(r.floor - floor) == 1), None
        )
        if not row:
            raise ValueError("Нет смежного плана")
        gaps = cad_floor_check.missing_floors(
            pub.data, pub.source, row, pub.frames[row.view].section, plans
        )
        gap = next((g for g in gaps if g.floor == floor), None)
        if not gap or not gap.plan_page or not gap.axes:
            raise ValueError("Нет единственного исключённого плана с общими осями")
        (page,) = (p for p in document.pages if p.page == gap.plan_page)
        if len(gap.thickness_mm) == 2:
            zones = cad_floor_zones.Scan.model_validate_json(
                await floor_sections.scan_pdf(
                    settings, storage, pub.revision, raw, axis_page=page.page, zones=True
                )
            )
            overlays.append(
                await cad_floor_zones.overlay(
                    session, pub.data, pub.frames, plans, page, gap, row, zones, slabs
                )
            )
            continue
        scan = Scan.model_validate_json(
            await floor_sections.scan_pdf(settings, storage, pub.revision, raw, axis_page=page.page)
        )
        trial = await cad_floor_axes.trial(
            session,
            pub.revision,
            pub.data,
            pub.frames,
            plans,
            page,
            gap,
            grid,
            scan.centers,
            slabs,
            scan.openings,
        )
        trials.append(trial)
        reports.append(
            {
                "gap": gap.model_dump(mode="json"),
                "choices": [choice.model_dump(mode="json") for choice in trial.choices],
                "checks": [
                    c.model_dump(mode="json", exclude=None if layers else {"layers"})
                    for c in trial.checks
                ],
                "openings": trial.openings.model_dump(
                    mode="json",
                    exclude=None if layers else {"intersections": {"__all__": {"boundary_norm"}}},
                ),
                "additional_views": len(page.diagnostics.region_candidates) - 1,
            }
        )
    combined = cad_floor_axes.combine(pub.revision, pub.data, trials) if trials else pub.data
    digest = combined.inputs_sha256
    if overlays:
        payload = json.dumps(overlays, sort_keys=True, allow_nan=False)
        digest = hashlib.sha256(f"zoned.v1:{digest}:{payload}".encode()).hexdigest()
    extra: dict[str, object] = {}
    if site or store_site:
        from app.cad_worker import site_trial

        model = await site_trial.generate(
            session, storage, settings, pub, raw, document, plans, trials, overlays, store_site
        )
        extra["site_sha256"] = hashlib.sha256(model.model_dump_json().encode()).hexdigest()
        extra["site"] = (
            model.model_dump(mode="json")
            if preview
            else {
                k: {"notes": v.notes, "supports": len(v.supports), "patches": len(v.patches)}
                for k, v in model.views.items()
            }
        )
    return {
        **extra,
        "publication": str(publication_id),
        "pdf_sha256": pub.data.source_sha256,
        "masks_sha256": pub.source.sha256,
        "accepted": False,
        "trials": reports,
        "original_floors": len(pub.data.floors),
        "trial_floors": len(combined.floors),
        "scene_floors": len(combined.floors) + len(overlays),
        "overlays": overlays,
        "trial_sha256": digest,
        "preview": combined.model_dump(mode="json") if preview else None,
    }


async def main() -> None:
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("project", type=UUID)
    cli.add_argument("publication", type=UUID)
    cli.add_argument("--gap", action="append", nargs=2, metavar=("GRID", "FLOOR"), required=True)
    cli.add_argument("--layers", action="store_true")
    cli.add_argument("--preview", action="store_true")
    cli.add_argument("--site", action="store_true")
    cli.add_argument("--store-site", action="store_true")
    args = cli.parse_args()
    try:
        async with get_session_factory()() as session:
            await session.execute(text("SET TRANSACTION READ ONLY"))
            report = await inspect_gaps(
                session,
                get_object_storage(),
                get_settings(),
                args.project,
                args.publication,
                [(grid, int(floor)) for grid, floor in args.gap],
                layers=args.layers,
                preview=args.preview,
                site=args.site,
                store_site=args.store_site,
            )
            print(json.dumps(report, ensure_ascii=False, allow_nan=False))
    except (
        ValueError,
        OSError,
        CadError,
        DomainError,
        ObjectNotFoundError,
        StorageUnavailableError,
    ) as exc:
        raise SystemExit(f"Оси КР: {exc}") from exc
    finally:
        await dispose_engine()


if __name__ == "__main__":
    asyncio.run(main())
