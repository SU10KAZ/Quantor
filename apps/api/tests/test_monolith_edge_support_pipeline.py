"""Доказательство края плиты проходит через публикацию масок в черновик тома КР."""

import json
from pathlib import Path
from uuid import uuid4

import pytest

from app.cad_worker import monolith_handler as worker
from app.contracts.cad_monolith import MONOLITH_PAGES_SCHEMA, MonolithPageFile, MonolithPagesFile
from app.models import DocumentRevision
from app.services import (
    cad_monolith_estimates,
    cad_sheet_axes,
    cad_sheet_bodies,
    cad_sheet_building,
)
from app.services.cad_monolith_regions import check_plan_masks
from tests.test_cad_sheet_building import _axes, _element, _page, _plan


def _proof(source: str = "e1") -> dict[str, object]:
    return {"source": source, "auto_parsed": True, "confirmed": True, "failed": []}


def _slab_masks(tmp_path: Path, *, labelled: bool = True) -> MonolithPagesFile:
    plate = (
        {"mm": 200, "top_mm": 0, "confirmed": True}
        if labelled
        else {"mm": None, "reason": "no_label", "candidate_mm": 200, "confirmed": True}
    )
    page = _page(
        1,
        axes=_axes(),
        elements=[_element("s1", "slab", perimeter="supported", edge_support=_proof())],
        plan=_plan(plates={"s1": plate}, uprights={}),
        page_size_pt=[500, 500],
        line_warning="supported_perimeter",
    )
    raw = {"schema": MONOLITH_PAGES_SCHEMA, "generator_version": "test", "pages": [page]}
    (tmp_path / "monolith_pages.json").write_text(json.dumps(raw), encoding="utf-8")
    _, document = worker._verified_output(tmp_path, [1], "test")
    return document


def test_adding_or_updating_edge_support_preserves_masks(tmp_path: Path) -> None:
    original = _slab_masks(tmp_path)
    changed = original.model_copy(deep=True)
    details = changed.pages[0].elements[0].details
    del details["edge_support"]
    assert worker._same_masks(changed, original)
    details["edge_support"] = _proof("e2")
    assert worker._same_masks(original, changed)

    worker._sync_auto_masks(tmp_path, changed)
    _, saved = worker._verified_output(tmp_path, [1], "test")
    assert saved.pages[0].elements[0].details["edge_support"] == _proof("e2")


@pytest.mark.parametrize("change", ["geometry", "perimeter", "class"])
def test_edge_support_cannot_hide_a_mask_change(tmp_path: Path, change: str) -> None:
    before = _slab_masks(tmp_path)
    after = before.model_copy(deep=True)
    slab = after.pages[0].elements[0]
    slab.details["edge_support"] = _proof("e2")
    if change == "geometry":
        slab.polygons_pt[0][0][2][0] += 1
    elif change == "perimeter":
        slab.details["perimeter"] = "contact"
    else:
        slab.element_class = "review"
    assert not worker._same_masks(before, after)


def _build(page: MonolithPageFile) -> cad_sheet_bodies.Built:
    plans = page.diagnostics.plan_views
    assert plans is not None
    (plan,) = plans.views
    view = cad_sheet_axes.sheet_view(page, plan, "1")
    return cad_sheet_bodies.build(view, cad_sheet_axes.anchor_seat(view), "volume")


@pytest.mark.parametrize("kind", ["review", "perimeter_review"])
@pytest.mark.parametrize("disputed", [True, False])
def test_disputed_edge_is_not_counted_as_generic_review(kind: str, disputed: bool) -> None:
    details = {"reason": "slab_unconfirmed"} if disputed else {}
    edge = _element("e1", kind, **details)
    page = MonolithPageFile.model_validate(
        _page(1, axes=_axes(), elements=[edge], plan=_plan(plates={}, uprights={}))
    )
    assert cad_sheet_bodies.disputed(page.elements[0]) is disputed
    built = _build(page)
    assert built.skipped == ({} if disputed else {"На проверке у человека": 1})
    assert not built.floors


def _publish(tmp_path: Path, *, labelled: bool = True) -> tuple[MonolithPagesFile, str]:
    document = _slab_masks(tmp_path, labelled=labelled)
    assert check_plan_masks(document.pages[0], None)[0]
    digest = worker._sync_auto_masks(tmp_path, document)["sha256"]
    assert isinstance(digest, str)
    raw = (tmp_path / "monolith_pages.json").read_bytes()
    (page,) = json.loads(raw)["pages"]
    assert page.get("approved", False) is False
    assert page.get("sheet_accepted", False) is False
    published = cad_monolith_estimates._document(raw, digest, [1])
    (slab,) = published.pages[0].elements
    assert slab.details["edge_support"] == _proof()
    assert slab.details["perimeter"] == "supported"
    assert slab.details["view"] == "1.1"
    return published, digest


def test_supported_edge_does_not_supply_missing_thickness(tmp_path: Path) -> None:
    document, _ = _publish(tmp_path, labelled=False)
    built = _build(document.pages[0])
    assert not built.floors and not built.shapes
    assert built.skipped == {
        "Плита без подтверждённой толщины. Внутри контура нет подписи толщины": 1
    }


@pytest.mark.parametrize("approved", [False, True])
def test_supported_slab_is_built_but_only_a_person_accepts_the_sheet(
    tmp_path: Path, approved: bool
) -> None:
    document, digest = _publish(tmp_path)
    built = _build(document.pages[0])
    assert not built.skipped
    (floor,) = built.floors
    (slab,) = floor.slabs
    assert (slab.kind, slab.top_mm, slab.thickness_mm) == ("slab", 0, 200)
    assert slab.shape in built.shapes
    assert slab.volume_m3 == pytest.approx(0.2)

    revision = DocumentRevision(
        id=uuid4(), document_id=uuid4(), source_filename="КР.pdf", source_sha256="b" * 64
    )
    model = cad_sheet_building.assemble(
        document,
        {1},
        revision=revision,
        job_id=uuid4(),
        masks_sha256=digest,
        approved={1} if approved else set(),
    )
    assert not model.excluded
    assert model.floors == built.floors
    assert model.accepted is False
    (view,) = model.views
    assert view.sheet_accepted is approved
    assert model.split is not None
    assert model.split.slabs_accepted_m3 == (slab.volume_m3 if approved else None)
    assert model.split.slabs_review_m3 == (None if approved else slab.volume_m3)
