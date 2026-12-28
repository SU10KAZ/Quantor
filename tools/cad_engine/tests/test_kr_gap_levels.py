"""Отметки внутри зазора: синтетический том на настоящих типах контракта."""

from __future__ import annotations

import json
import unittest
from uuid import UUID

from app.contracts.cad_slab_preview import (
    CadSheetBuildingRead,
    CadSheetFloorRead,
    CadSheetOmittedRead,
    CadSheetSlabRead,
    CadSheetVerticalGapRead,
    CadSheetVerticalRead,
    CadSheetViewRead,
    SheetFrame,
)
from kr_gap_levels import LevelIndex

RING = [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 0.0)]


def model() -> CadSheetBuildingRead:
    omitted = CadSheetOmittedRead(count=0, volume_m3=0, without_volume=0)
    return CadSheetBuildingRead(
        revision_id=UUID(int=1),
        job_id=UUID(int=2),
        document_id=UUID(int=3),
        filename="КР.pdf",
        source_sha256="a" * 64,
        masks_sha256="b" * 64,
        generator_version="test",
        note="Синтетический том",
        grid_release_id=None,
        views_total=0,
        views_seated=0,
        reference=None,
        residual_mm=None,
        views=[],
        floors=[],
        shapes_m={},
        verticals_m={},
        excluded={},
        slabs_m3=0,
        verticals_m3=0,
        volume_gap_m3=0,
        omitted_zones=omitted,
        omitted_beams=omitted,
        omitted_capitals=omitted,
    )


def level(
    m: CadSheetBuildingRead,
    view: str,
    top: int,
    *,
    frame: SheetFrame = "volume",
    slabs: tuple[int, ...] | None = None,
    heights: tuple[int, ...] = (2800,),
) -> CadSheetFloorRead:
    """Этаж вида; `slabs` — верх каждой плиты, по умолчанию одна на отметке вида."""
    if all(v.view != view for v in m.views):
        m.views.append(
            CadSheetViewRead(
                view=view,
                title=f"План {view}",
                common_axes=(3, 3),
                residual_mm=1,
                frame=frame,
                frame_note=None,
            )
        )
    key = f"{view}/{top}" if heights else None
    if key:
        m.verticals_m[key] = [
            CadSheetVerticalRead(
                id=f"v{i}", kind="column", polygons_m=[[RING]], height_mm=h
            )
            for i, h in enumerate(heights)
        ]
    floor = CadSheetFloorRead(
        view=view,
        frame=frame,
        floor=None,
        top_mm=top,
        slabs=[
            CadSheetSlabRead(
                shape=f"{view}:s{i}",
                kind="slab",
                top_mm=z,
                thickness_mm=200,
                area_m2=1,
                volume_m3=0.2,
                holes=0,
            )
            for i, z in enumerate((top,) if slabs is None else slabs)
        ],
        verticals=key,
        vertical_gaps=[],
    )
    m.floors.append(floor)
    return floor


class LevelIndexTests(unittest.TestCase):
    def test_strict_interval_boundaries_and_order(self) -> None:
        m = model()
        for view, top in (("4", 9000), ("2", 3000), ("1", 0), ("3", 6000)):
            level(m, view, top)
        before = m.model_dump_json()
        index = LevelIndex(m)
        r = index.explain("volume", 9000, 0)
        self.assertEqual(r, index.explain("volume", 0, 9000))
        self.assertEqual(r["code"], "levels_confirmed")
        found = [(x["view"], x["top_mm"]) for x in r["levels"]]
        self.assertEqual(found, [("2", 3000), ("3", 6000)])
        self.assertEqual([x["top_mm"] for x in r["boundary_levels"]], [0, 9000])
        near = index.explain("volume", 2999, 3001)
        self.assertEqual([x["top_mm"] for x in near["levels"]], [3000])
        self.assertEqual(near["boundary_levels"], [])
        self.assertNotIn("polygons_m", json.dumps(r, ensure_ascii=False))
        # Правка ответа не доходит ни до индекса, ни до модели.
        r["levels"][0]["slabs"]["tops_mm"].clear()
        r["levels"][0]["view_notes"].append("x")
        self.assertEqual(
            index.explain("volume", 0, 9000)["levels"][0]["slabs"]["tops_mm"], [3000]
        )
        self.assertEqual(m.model_dump_json(), before)

    def test_absent_levels_are_not_invented(self) -> None:
        m = model()
        level(m, "1", 0)
        level(m, "2", 12000)
        level(m, "3", 6000, frame="building")
        index = LevelIndex(m)
        r = index.explain("volume", 0, 12000)
        self.assertEqual((r["code"], r["levels"]), ("no_intermediate_levels", []))
        self.assertIn("исходными масками", r["note"])
        self.assertEqual([x["view"] for x in r["boundary_levels"]], ["1", "2"])
        other = index.explain("building", 0, 12000)
        self.assertEqual([x["view"] for x in other["levels"]], ["3"])
        empty = LevelIndex(model()).explain("building", 0, 1)
        self.assertEqual(empty["code"], "no_levels_in_frame")

    def test_empty_interval_lists_boundary_once(self) -> None:
        m = model()
        level(m, "1", 0)
        r = LevelIndex(m).explain("volume", 0, 0)
        self.assertEqual((r["code"], r["levels"]), ("empty_interval", []))
        self.assertEqual(len(r["boundary_levels"]), 1)

    def test_missing_bodies_and_heights(self) -> None:
        m = model()
        level(m, "1", 1000, slabs=())
        level(m, "2", 2000, heights=())
        gap = level(m, "3", 3000, heights=(2500, 2800))
        gap.vertical_gaps.append(
            CadSheetVerticalGapRead(
                reason="Высота не подтверждена", count=1, volume_gap_m3=None
            )
        )
        m.verticals_m["3/3000"][0].counted_share = 0.4
        index = LevelIndex(m)
        r = index.explain("volume", 0, 4000)
        self.assertEqual(r["code"], "levels_incomplete")
        self.assertEqual(
            [x["issues"] for x in r["levels"]],
            [["no_slabs"], ["no_verticals"], ["height_gap"]],
        )
        last = r["levels"][2]
        self.assertEqual(
            last["verticals"],
            {"count": 2, "partial": 1, "height_mm": [2500, 2800], "notes": []},
        )
        self.assertIsNone(last["height_gaps"][0]["volume_gap_m3"])
        level(m, "4", 3500)
        self.assertEqual(
            LevelIndex(m).explain("volume", 0, 4000)["code"], "levels_mixed"
        )

    def test_view_notes_stay_with_their_view(self) -> None:
        m = model()
        level(m, "9.1", 1000)
        level(m, "9.1", 2000)
        level(m, "9.2", 2000)
        repeat = "Повтор: плита этажа показана на листе 8: 1 шт."
        m.excluded = {
            "9": ["Схема «Б» без контуров. Причина не записана"],
            "9.1": ["Край плиты не подтверждён: 1 шт."],
            "9.2": [repeat],
        }
        a, b, c = LevelIndex(m).explain("volume", 0, 3000)["levels"]
        # Замечание вида не привязано к этажу: под вопросом оба, и это видно по view_levels.
        self.assertEqual(
            (a["issues"], b["issues"]), (["view_excluded"], ["view_excluded"])
        )
        self.assertEqual((a["view_levels"], c["view_levels"]), (2, 1))
        self.assertEqual(
            (c["view"], c["status"], c["view_notes"]), ("9.2", "confirmed", [repeat])
        )

    def test_slab_own_mark_is_not_a_storey(self) -> None:
        m = model()
        level(m, "1", 0, slabs=(0, 0, 450))
        level(m, "2", 3000)
        index = LevelIndex(m)
        r = index.explain("volume", 0, 3000)
        self.assertEqual(r["code"], "slab_marks_only")
        (own,) = r["levels"]
        self.assertEqual(
            (own["top_mm"], own["floor_top_mm"], own["status"]), (450, 0, "slab_mark")
        )
        self.assertEqual((own["slabs"]["count"], own["verticals"]), (1, None))
        self.assertEqual(r["boundary_levels"][0]["slabs"]["count"], 3)
        # Рядом с отметкой этажа отметка плиты на вывод не влияет.
        self.assertEqual(index.explain("volume", -1, 3000)["code"], "levels_confirmed")

    def test_broken_input(self) -> None:
        m = model()
        floor = level(m, "1", 0)
        with self.assertRaisesRegex(ValueError, "система координат: sheet"):
            LevelIndex(m).explain("sheet", 0, 1)
        floor.verticals = "missing"
        with self.assertRaisesRegex(ValueError, "вертикалей missing"):
            LevelIndex(m)
        floor.verticals = None
        floor.frame = "building"
        with self.assertRaisesRegex(ValueError, "Вид 1"):
            LevelIndex(m)


if __name__ == "__main__":
    unittest.main()
