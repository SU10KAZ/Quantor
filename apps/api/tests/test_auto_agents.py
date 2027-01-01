"""Явный допуск автохода отдельно от доступа к ручным командам."""

import json
from uuid import UUID, uuid4

from sqlalchemy.ext.asyncio import AsyncSession

from app.cad_worker import monolith_ai_calibrate as cal
from app.cad_worker import monolith_ai_review, monolith_handler
from app.core.config import Settings
from app.models import Job
from app.services import ai_loop, pipeline_auto, project_ai_pipeline
from tests.test_pipeline_auto import _project
from tests.test_pipeline_auto_all import SINCE, _converts, _passports_done, _volume, all_settings


def _profile(pid: UUID) -> dict[str, object]:
    return {
        "project_id": str(pid),
        "model": "claude-opus-5-6",
        "sources": {"guide": "/data/guide.md"},
    }


def _settings(*ids: UUID) -> Settings:
    return all_settings(
        cad_ai_manual_profiles=json.dumps([_profile(i) for i in ids]),
        cad_ai_auto_projects=frozenset(ids),
        pipeline_auto_kr_all=True,
        cad_review_ssh_config="/config",
    )


def test_review_does_not_grant_paid_automation() -> None:
    pid, other = uuid4(), uuid4()
    s = _settings(pid, other)
    manual = s.model_copy(update={"cad_ai_auto_projects": frozenset({pid})})
    assert ai_loop.pilot_for_project(pid, manual)
    assert ai_loop.review_profile(other, manual)
    assert not ai_loop.pilot_for_project(other, manual)
    assert not ai_loop.automatic_profile(pid, _settings())
    assert not ai_loop.automatic_profile(pid, s.model_copy(update={"cad_ai_manual_profiles": ""}))
    assert not ai_loop.automatic_profile(None, s)
    assert monolith_ai_review.resolve_monolith_ai_pilot(pid, s) == ("/config", "claude-opus-5-6")


async def test_new_plans_and_limits_including_migrated_pilot(db_session: AsyncSession) -> None:
    first, second = await _project(db_session), await _project(db_session)
    s = _settings(first.id, second.id).model_copy(
        update={
            "pipeline_auto": json.dumps(
                {"project_ids": [str(first.id)], "max_cad_sheets_per_project": 0}
            ),
            "cad_ai_loop": json.dumps(_profile(first.id)),
            "pipeline_auto_max_sheets_per_project": 2,
        }
    )
    for project in (first, second):
        assert await pipeline_auto.auto_since(db_session, project, s) == SINCE
        assert (await project_ai_pipeline.build(db_session, project, s)).automatic
        await _volume(db_session, project, "АР1.pdf", plans=3)
        await _passports_done(db_session, project, s)
        assert len(await _converts(db_session, project)) == 2


def test_new_volume_calibrated_at_most_once() -> None:
    pid = uuid4()
    s = _settings(pid)
    job = Job(project_id=pid, attempt=1, payload={"stage_mode": "auto_masks", "auto_start": True})
    check = monolith_handler._automatic_calibration
    assert check(job, s)
    for field, v in [
        ("cad_ai_auto_projects", frozenset()),
        ("cad_review_ssh_config", ""),
        ("pipeline_auto_since", None),
        ("pipeline_auto_kr_all", False),
    ]:
        assert not check(job, s.model_copy(update={field: v}))
    job.attempt = 2
    assert not check(job, s)
    job.attempt = 1
    job.payload["previous_job_id"] = str(uuid4())
    assert not check(job, s)
    job.payload = {"stage_mode": "auto_masks"}
    assert not check(job, s)


def test_hints_never_replace_dimensions_or_rules() -> None:
    draft = cal.validate_volume_profile_candidate(
        {
            "schema": cal.VOLUME_PROFILE_SCHEMA,
            "source": "auto_probe",
            "hints": {"slab_gray_min": 206},
        },
        fallback_name="draft",
    )
    reply = {
        "overrides": {"title_regex": "."},
        "hints": {"slab_gray_min": 178, "hatch_target_pen_pt": 0.2},
    }
    result = cal.automatic_hints(draft, reply)
    assert (
        result
        and result["overrides"] == {}
        and result["hints"] == {"slab_gray_min": 206, "hatch_target_pen_pt": 0.2}
    )
    assert cal.automatic_hints(draft, {"hints": {"hatch_target_pen_pt": -5}}) is None


async def test_facade_uses_whole_new_ar_once_and_skips_other_sections(
    db_session: AsyncSession,
) -> None:
    from sqlalchemy import select

    from app.domain import JobType
    from app.models import SheetPassport

    project = await _project(db_session)
    rev = await _volume(db_session, project, "АР4.pdf", plans=0)
    await _volume(db_session, project, "ИОС1.pdf", plans=0)
    for row in await db_session.scalars(
        select(SheetPassport).where(SheetPassport.project_id == project.id)
    ):
        row.sheet_kind = "facade"
    await db_session.commit()
    s = all_settings(
        pipeline_auto_facades=True, feature_flags="cad.export=true,cad.facades_v2=true"
    )
    sel = select(Job).where(Job.project_id == project.id, Job.job_type == JobType.CAD_FACADES)
    await _passports_done(db_session, project, all_settings(pipeline_auto_facades=True))
    assert await db_session.scalar(sel) is None
    await _passports_done(db_session, project, s)
    await _passports_done(db_session, project, s)
    [j] = list(await db_session.scalars(sel))
    assert j.payload["revision_id"] == str(rev.id)
    assert j.payload["page_indexes"] is None and j.payload["auto_start"]


def test_facade_passport_excludes_prose() -> None:
    assert not pipeline_auto._facade_drawing(
        "Фасады надземной части здания с вентилируемой отделкой"
    )
    assert pipeline_auto._facade_drawing("Фасад в осях А — К")
    assert pipeline_auto._facade_drawing("Северный фасад многоквартирного корпуса 12")
