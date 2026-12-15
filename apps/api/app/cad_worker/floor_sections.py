"""Разовое дополнение опубликованной сборки КР: python -m app.cad_worker.floor_sections."""

import argparse
import asyncio
import hashlib
import json
import tempfile
from dataclasses import dataclass
from pathlib import Path
from uuid import UUID

from pydantic import TypeAdapter
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.cad_worker.handler import CadError, _download, _run
from app.contracts.cad_monolith import MonolithSectionFile
from app.contracts.cad_slab_preview import CadMaskSourceRead, CadSlabPreviewRead
from app.core.config import Settings, get_settings
from app.db.session import dispose_engine, get_session_factory
from app.errors import DomainError
from app.models import DocumentRevision, Job, Project, Sheet
from app.services import (
    cad,
    cad_floor_sections,
    cad_mask_import,
    cad_mask_site,
    cad_pins,
    cad_slab_preview,
    feature_flags,
)
from app.storage import get_object_storage
from app.storage.base import ObjectNotFoundError, ObjectStorage, StorageUnavailableError

_SCRIPT = Path(__file__).resolve().parents[4] / "tools/cad_engine/monolith_levels.py"


def _read_result(out: Path, limit: int = cad_floor_sections.MAX_BYTES) -> bytes:
    if out.is_symlink() or not out.is_file() or out.stat().st_size > limit:
        raise ValueError("Нет допустимого файла диагностики")
    return out.read_bytes()


async def verified_masks(
    storage: ObjectStorage,
    revision: DocumentRevision,
    job: Job,
    source: CadMaskSourceRead,
) -> bytes:
    if job.payload["stage_mode"] == "auto_masks":
        raw = await cad_mask_site.auto_artifact(storage, job, revision.id, source.sha256)
    else:
        key = cad.current_result(job)["mask_inputs_key"]
        raw = await cad_slab_preview._bytes(storage, key, cad_mask_import.MAX_BYTES)
    if hashlib.sha256(raw).hexdigest() != source.sha256:
        raise ValueError("Изменился файл масок")
    return raw


async def scan_pdf(
    settings: Settings,
    storage: ObjectStorage,
    revision: DocumentRevision,
    raw: bytes,
    *,
    axis_page: int | None = None,
    zones: bool = False,
    site: bytes | None = None,
) -> bytes:
    generators = cad_pins.generators_root(settings)
    python = settings.cad_engine_python.strip()
    if (
        not generators
        or not await asyncio.to_thread(Path(python).is_file)
        or not await asyncio.to_thread(_SCRIPT.is_file)
    ):
        raise ValueError("Требуется образ CAD-исполнителя")
    if settings.cad_work_root:
        await asyncio.to_thread(
            Path(settings.cad_work_root).mkdir, mode=0o700, parents=True, exist_ok=True
        )
    with tempfile.TemporaryDirectory(dir=settings.cad_work_root or None) as tmp:
        root = Path(tmp)
        pdf, masks, out = root / "source.pdf", root / "masks.json", root / "sections.json"
        await asyncio.to_thread(masks.write_bytes, raw)
        if site:
            await asyncio.to_thread((root / "site.json").write_bytes, site)
        del raw
        await _download(storage, revision, pdf)
        code, _ = await _run(
            [
                python,
                "-I",
                "-B",
                str(_SCRIPT),
                "--pdf",
                str(pdf),
                "--masks",
                str(masks),
                "--generators",
                str(generators),
                "--out",
                str(out),
                *(["--axis-page", str(axis_page)] if axis_page is not None else []),
                *(["--zones"] if zones else []),
                *(["--site", str(root / "site.json")] if site else []),
            ],
            limit_seconds=settings.cad_total_timeout_seconds,
            memory_limit_mb=settings.cad_max_memory_mb,
        )
        if code:
            raise ValueError("Не удалось извлечь подписи PDF")
        if site:
            from app.services.cad_site_trial import MAX_BYTES

            return await asyncio.to_thread(_read_result, out, MAX_BYTES)
        return await asyncio.to_thread(_read_result, out)


async def _scan(
    settings: Settings,
    storage: ObjectStorage,
    revision: DocumentRevision,
    job: Job,
    source: CadMaskSourceRead,
) -> dict[str, MonolithSectionFile]:
    result = await scan_pdf(
        settings, storage, revision, await verified_masks(storage, revision, job, source)
    )
    return TypeAdapter(dict[str, MonolithSectionFile]).validate_json(result)


@dataclass(frozen=True)
class Publication:
    project: Project
    revision: DocumentRevision
    job: Job
    source: CadMaskSourceRead
    data: CadSlabPreviewRead
    frames: dict[str, cad_mask_site.Projection]


async def active_publication(
    session: AsyncSession,
    storage: ObjectStorage,
    settings: Settings,
    project_id: UUID,
    publication_id: UUID,
    plans: dict[str, cad_mask_site.PlanCheck] | None = None,
) -> Publication:
    project = await session.get(Project, project_id)
    if not project:
        raise ValueError("Проект недоступен")
    flags = await feature_flags.as_mapping(
        session, settings, feature_flags.EvaluationContext(workspace_id=project.workspace_id)
    )
    if not flags["cad.export"]:
        raise ValueError("CAD выключен")
    frames: dict[str, cad_mask_site.Projection] = {}
    building = await cad_mask_import.building(
        session, storage, project, projections=frames, plans=plans
    )
    data = building.preview
    source = next((s for s in building.sources if s.job_id == publication_id), None)
    if not data or not source or source.revision_id != data.revision_id:
        raise ValueError("Нет действующей публикации поэтажных масок")
    revision = await cad_slab_preview.current_revision(session, project, data.revision_id)
    job = await session.get(Job, publication_id)
    if not job:
        raise ValueError("Задание недоступно")
    return Publication(project, revision, job, source, data, frames)


async def enrich(
    session: AsyncSession,
    storage: ObjectStorage,
    settings: Settings,
    project_id: UUID,
    publication_id: UUID,
    *,
    dry_run: bool,
) -> cad_floor_sections.SectionFile:
    pub = await active_publication(session, storage, settings, project_id, publication_id)
    if any(p.section for p in pub.frames.values()):
        raise ValueError("Разрезы уже встроены в публикацию")
    project, revision, job = pub.project, pub.revision, pub.job
    source, data = pub.source, pub.data
    if existing := await cad_floor_sections.read(storage, project, source, data):
        return existing
    scanned = await _scan(settings, storage, revision, job, source)
    grids = {r.grid for r in data.floors}
    sections = {g: s for g, s in scanned.items() if g in grids and s.labels}
    if not sections:
        raise ValueError("Нет однозначного разреза для корпусов сборки")
    pages = {
        n + 1
        for n in await session.scalars(
            select(Sheet.page_index).where(Sheet.revision_id == revision.id)
        )
    }
    for grid, section in sections.items():
        if (
            section.page not in pages
            or any(s.page_index == section.page for s in source.sheets)
            or any(
                row.grid == grid and row.section_page not in (None, section.page)
                for row in data.floors
            )
        ):
            raise ValueError("Разрез не соответствует листам ревизии или опоре сборки")
    result = cad_floor_sections.SectionFile(
        revision=revision.id,
        publication=job.id,
        pdf=data.source_sha256,
        masks=source.sha256,
        sections=sections,
    )
    raw = result.model_dump_json().encode()
    if len(raw) > cad_floor_sections.MAX_BYTES:
        raise ValueError("Превышен размер файла разрезов")
    if not dry_run:
        # Сериализовать только запись дополнения. Старая публикация не может
        # подменить новую: у каждой собственный ключ и проверяемые хеши.
        if not await session.scalar(select(Job.id).where(Job.id == job.id).with_for_update()):
            raise ValueError("Публикация недоступна")
        if not await cad_floor_sections.read(storage, project, source, data):
            await storage.put_bytes(
                cad_floor_sections.key(project, source),
                raw,
                content_type="application/json",
                metadata={"sha256": hashlib.sha256(raw).hexdigest()},
            )
        if await cad_floor_sections.read(storage, project, source, data) != result:
            raise ValueError("Сохранён другой комплект разрезов")
    return result


async def main() -> None:
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("project", type=UUID)
    cli.add_argument("publication", type=UUID)
    cli.add_argument("--dry-run", action="store_true")
    args = cli.parse_args()
    try:
        async with get_session_factory()() as session:
            result = await enrich(
                session,
                get_object_storage(),
                get_settings(),
                args.project,
                args.publication,
                dry_run=args.dry_run,
            )
            print(
                json.dumps(
                    {
                        "dry_run": args.dry_run,
                        "publication": str(result.publication),
                        "sections": {
                            g: {"page": s.page, "levels": len(s.labels)}
                            for g, s in result.sections.items()
                        },
                    }
                )
            )
    except (
        ValueError,
        OSError,
        CadError,
        DomainError,
        ObjectNotFoundError,
        StorageUnavailableError,
    ) as exc:
        raise SystemExit(f"Разрезы КР: {exc}") from exc
    finally:
        await dispose_engine()


if __name__ == "__main__":
    asyncio.run(main())
