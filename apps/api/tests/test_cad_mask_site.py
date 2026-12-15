"""Контроль совмещения двух корпусов по фундаменту, включая повёрнутый лист."""

import hashlib
import json
import uuid
from datetime import UTC, datetime

import pytest

from app.contracts.cad_monolith import CadMonolithSheetRead, MonolithPagesFile
from app.contracts.cad_slab_preview import CadMaskSourceRead
from app.models import DocumentRevision
from app.services.cad_mask_site import SiteLayout, assemble, automatic_floors
from app.services.cad_site_trial import TrialFile, evidence, layout_digest


def _page(n: int, rotation: int, start: int) -> dict[str, object]:
    # Второй корпус сдвинут на 60 pt относительно первого на общем плане.
    grids = {}
    marks = []
    for grid in ["1", "2"] if n == 1 else ["2"]:
        x = start + (60 if n == 1 and grid == "2" else 0)
        xs = {f"{i}/{grid}": x + 5 * i for i in range(3)}
        ys = {f"{letter}/{grid}": 10 + 5 * i for i, letter in enumerate("ABC")}
        marks.extend([*xs, *ys])
        grids[grid] = {
            "x_pt": {k: 100 - v if rotation else v for k, v in xs.items()},
            "y_pt": ys,
            "rotation_deg": rotation,
        }
    corners = [(start, 10), (start + 10, 10), (start + 10, 20), (start, 20), (start, 10)]
    return {
        "page": n,
        "status": "ok",
        "sheet": {},
        "diagnostics": {
            "page_size_pt": [100, 100],
            "rotation": rotation,
            "view_scales": {
                f"1.{g}": {"source": "axis_grid", "confirmed": True, "mm_per_pt": 100}
                for g in grids
            },
            "region_candidates": [
                {
                    "roi": 1,
                    "bounds_norm": [0, 0, 1, 1],
                    "axes": None,
                    "building_axes": grids,
                    "line_confirmed_marks": marks,
                }
            ],
        },
        "elements": [
            {
                "id": "p",
                "class": "foundation" if n == 1 else "slab",
                "polygons_pt": [[[(y, 100 - x) if rotation else (x, y) for x, y in corners]]],
                "details": {"roi": 1},
            }
        ],
    }


def test_reference_grid_is_not_a_local_origin() -> None:
    doc = MonolithPagesFile.model_validate(
        {"generator_version": "test", "pages": [_page(1, 0, 5), _page(2, 90, 15)]}
    )
    layout = SiteLayout.model_validate(
        {
            "version": "mask_site.v1",
            "reference": "1.1",
            "pdf": "a" * 64,
            "masks": "b" * 64,
            "levels": [
                {
                    "label": str(n),
                    "zone": "underground" if n == 1 else "tower",
                    "grid": None if n == 1 else "2",
                    "slab_view": f"{n}.1",
                    "top_mm": z,
                    "thickness_mm": None,
                    "vertical_view": None,
                    "vertical_top_mm": None,
                    "note": "",
                }
                for n, z in [(1, -3000), (2, 4500), (2, 8000)]
            ],
        }
    )
    rid, jid = uuid.uuid4(), uuid.uuid4()
    result = assemble(layout, doc, rid, jid)
    assert not result.accepted and len(result.levels) == 3 and len(result.views) == 2
    artifact = TrialFile.model_validate(
        {
            "revision": rid,
            "publication": jid,
            "pdf": layout.pdf,
            "masks": layout.masks,
            "layout": layout_digest(layout),
            "inputs": "c" * 64,
            "views": {"1.1": {"notes": ["Проверить отметку"]}},
        }
    )
    assert artifact.bind(result, layout).accepted is False
    changed = layout.model_copy(deep=True)
    changed.levels[0].top_mm += 100
    with pytest.raises(ValueError, match="схеме"):
        artifact.bind(result, changed)
    with pytest.raises(ValueError, match="схеме"):
        artifact.bind(result.model_copy(update={"job_id": uuid.uuid4()}), layout)
    assert result.views["2.1"].slabs_m[0][0][0] == pytest.approx((6.5, -1.0))
    scale = doc.pages[1].diagnostics.view_scales["1.2"]
    scale.source = "dimension_chains"
    with pytest.raises(ValueError, match="Масштаб сетки"):
        assemble(layout, doc, rid, jid)
    scale.engine_status = "dimension_checks_passed"
    assert assemble(layout, doc, rid, jid).views == result.views
    region = doc.pages[1].diagnostics.region_candidates[0]
    region.building_axes["2"].x_pt["1/2"] += 1
    with pytest.raises(ValueError, match="Не согласованы"):
        assemble(layout, doc, rid, jid)
    region.marker_warnings.append("1/2: два центра")
    with pytest.raises(ValueError, match="Недостаточно"):
        assemble(layout, doc, rid, jid)


def test_site_evidence_does_not_use_image_summary_as_a_schedule() -> None:
    proof = evidence(
        [
            (1, uuid.uuid4(), "text", "Колонны предусмотрены сечением: 800×400 и 500х700мм."),
            (
                2,
                uuid.uuid4(),
                "image",
                "> **Stamp:** Наименование листа: План −1 |\n"
                "Колонны предусмотрены сечением: 200x200мм.",
            ),
            (3, uuid.uuid4(), "image", "**Entities:** Разрез 1-1; −0.600; +5.200"),
        ]
    )
    assert proof["sizes"] == [(400, 800), (500, 700)]
    assert proof["sections"] == {-600: [3], 5200: [3]}
    assert proof["titles"] == {2: ["план -1"]}


def test_site_notes_keep_their_own_building_and_exclude_image_summaries() -> None:
    quote = "- Плита технического подполья на отм. +3.500 -200мм"
    proof = evidence(
        [
            (1, uuid.uuid4(), "image", quote),
            (
                2,
                uuid.uuid4(),
                "table",
                f"##### Корпус 3 (8 этажей)\n{quote}\n"
                "### Стилобат\nНаружная стена – толщина 300мм.",
            ),
            (3, uuid.uuid4(), "text", "Отметка верха фундаментных плит −6,500"),
        ]
    )
    notes = proof["notes"]
    assert isinstance(notes, list)
    assert [(n["grid"], n["quote"]) for n in notes] == [
        ("3", quote),
        (None, "Наружная стена – толщина 300мм."),
        (None, "Отметка верха фундаментных плит -6,500"),
    ]


def test_automatic_floor_alignment_and_missing_storey() -> None:
    rev = DocumentRevision(
        id=uuid.uuid4(), document_id=uuid.uuid4(), source_filename="p.pdf", source_sha256="b" * 64
    )
    pages = []
    sheets = []
    for n, floors in [(2, [3, 4]), (3, [5]), (4, [7])]:
        page = json.loads(json.dumps(_page(n, 90 if n == 3 else 0, 10 * n)))
        page["sheet"] = {"kind": "combined"}
        diag = page["diagnostics"]
        region = diag["region_candidates"][0]
        region["axes"] = region["building_axes"]["2"]
        diag["plan_evidence"] = {
            "roi": 1,
            "floors": floors,
            "tops_mm": {str(f): 3300 * f for f in floors},
            "thickness_mm": [200],
            "source": "table" if len(floors) > 1 else "plan",
        }
        slab = page["elements"][0]
        slab["details"]["view"] = f"{n}.1"
        page["elements"].append({**slab, "id": "v", "class": "vertical"})
        diag["vertical_classes"] = {"v": {"kind": "column" if n != 4 else "perimeter_review"}}
        pages.append(page)
        sheets.append(
            CadMonolithSheetRead(
                id=uuid.uuid4(),
                revision_id=rev.id,
                page_index=n,
                sheet_kind="combined",
                extraction_mode="vector_fill",
                mask_status="needs_review",
                building_keys=["2"],
                title=None,
                elevation_m=None,
                counts={"slab": 1, "vertical": 1},
                areas_m2={},
                has_masks=True,
                has_mask_3d=True,
                qa_notes=[],
                updated_at=datetime.now(UTC),
            )
        )

    def artifact() -> tuple[bytes, CadMaskSourceRead]:
        raw = json.dumps({"generator_version": "test", "pages": pages}).encode()
        return raw, CadMaskSourceRead(
            revision_id=rev.id,
            job_id=uuid.uuid4(),
            filename=rev.source_filename,
            sheets=sheets,
            sha256=hashlib.sha256(raw).hexdigest(),
        )

    raw, source = artifact()
    result = automatic_floors(raw, rev, source)
    assert result and not result.accepted
    assert result.total_m3 == pytest.approx(0.8)
    assert result.shapes_m["2.1"] == result.shapes_m["3.1"] == result.shapes_m["4.1"]
    assert [r.vertical_top_mm for r in result.floors] == [13000, 16300, None, None]
    assert result.verticals_m["3.1"][0].kind == "column"
    assert not result.verticals_m["4.1"]
    with pytest.raises(ValueError, match="комплект"):
        automatic_floors(raw + b" ", rev, source)
    pages[1]["diagnostics"]["region_candidates"][0]["building_axes"]["2"]["x_pt"]["1/2"] += 1
    raw, source = artifact()
    reduced = automatic_floors(raw, rev, source)
    assert reduced and [r.floor for r in reduced.floors] == [3, 4, 7]
    assert reduced.floors[1].vertical_top_mm is None and "3.1" in reduced.excluded
    pages[1]["diagnostics"]["plan_evidence"]["tops_mm"] = {"5": 13350}
    raw, source = artifact()
    conflict = automatic_floors(raw, rev, source)
    assert conflict and [r.floor for r in conflict.floors] == [7]
    assert set(conflict.excluded) == {"2", "3"}
