"""Соответствие типового этажа паспорту и сцене при сборке нескольких томов."""

from uuid import uuid4

import pytest

from app.models import DocumentRevision
from app.services import cad_mask_site, cad_monolith_estimates, cad_site_auto
from app.services.cad_monolith_regions import check_plan_masks
from app.services.cad_volume_assembly import Volume, assemble
from tests.test_cad_fresh_masks import _control_grid, _document, _fresh, _volume


def test_disjoint_grids_explain_why_two_volumes_cannot_be_joined() -> None:
    a, b = _volume(2, grid="8"), _volume(3, grid="9")
    assert assemble([a]) == ([], {})
    scenes, holds = assemble([a, b])
    assert not scenes and set(holds) == {"8", "9"}
    assert all("только в одном томе" in reason for reason in holds.values())
    assert assemble([b, a]) == (scenes, holds)
    missing = Volume(b.job, None, b.pages, b.draft)
    scenes, holds = assemble([a, missing])
    assert not scenes and "Нет этажей" in holds["9"]


def _typical_volume() -> Volume:
    page = _fresh(1, 2, 2)
    _control_grid(page)
    assert check_plan_masks(page, None)[0]
    doc = _document(page)
    revision = DocumentRevision(
        id=uuid4(), document_id=uuid4(), source_filename="p.pdf", source_sha256="a" * 64
    )
    digest, job = "b" * 64, uuid4()
    rows, skipped, _ = cad_monolith_estimates.plan_rows(doc, {1})
    preview = cad_mask_site.project_floors(doc, revision, digest, rows, skipped)
    draft = cad_site_auto.build(doc, revision.id, job, digest)
    assert preview and draft.scenes
    return Volume(job, preview, {1: page}, draft)


def test_shared_view_is_local_to_volume_and_can_cover_two_floors() -> None:
    lower, upper = _volume(1), _typical_volume()
    for level in upper.draft.scenes["8"].levels:
        level.label = "Типовой этаж"
    scenes, holds = assemble([upper, lower])
    assert not holds
    (scene,) = scenes
    first, second, third = scene.levels
    assert first.view != second.view == third.view
    assert [scene.views[r.view].job_id for r in scene.levels] == [lower.job, upper.job, upper.job]
    assert {v.view for v in scene.views.values()} == {"1.1"}
    assert [r.vertical_top_mm for r in scene.levels] == [5800, 8800, None]


def test_third_floor_cannot_stand_in_for_second_on_shared_view() -> None:
    upper = _typical_volume()
    assert upper.preview
    second, third = upper.preview.floors
    assert second.view == third.view and (second.top_mm, third.top_mm) == (6000, 9000)
    upper.preview.floors = [third.model_copy(update={"floor": second.floor})]
    scenes, holds = assemble([_volume(1), upper, _volume(1, grid="9"), _volume(2, grid="9")])
    assert set(holds) == {"8"}
    assert [scene.grid for scene in scenes] == ["9"]
    assert scenes[0].levels[0].vertical_top_mm == 5800


@pytest.mark.parametrize("defect", ["revision", "sha", "built", "top", "thickness"])
def test_passport_must_match_publication_and_floor(defect: str) -> None:
    upper = _typical_volume()
    passport = upper.draft.passport
    info = passport.grids["8"]
    if defect == "revision":
        passport.pdf_revision = uuid4()
    elif defect == "sha":
        passport.masks_sha256 = "c" * 64
    elif defect == "built":
        info.built[3] = "2.1"
    elif defect == "top":
        info.tops_mm[3] = info.tops_mm[2]
    else:
        info.thickness_mm[3] += 1
    scenes, holds = assemble([_volume(1), upper])
    assert not scenes and set(holds) == {"8"}


@pytest.mark.parametrize(
    "defect", ["grid", "slab", "vertical", "missing_vertical", "duplicate", "missing"]
)
def test_each_floor_requires_one_matching_scene_level(defect: str) -> None:
    upper = _typical_volume()
    levels = upper.draft.scenes["8"].levels
    third = levels[1]
    if defect == "grid":
        third.grid = "9"
    elif defect == "slab":
        third.slab_view = "2.1"
    elif defect == "vertical":
        third.vertical_view = "2.1"
    elif defect == "missing_vertical":
        third.vertical_view = None
    elif defect == "duplicate":
        levels.append(third.model_copy())
    else:
        levels.pop()
    scenes, holds = assemble([_volume(1), upper])
    assert not scenes and set(holds) == {"8"}
