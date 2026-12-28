"""Синтетические тома CadSheetBuildingRead без БД, хранилища и сетевых вызовов."""

from __future__ import annotations

import io
import json
import re
import unittest
from contextlib import redirect_stdout
from copy import deepcopy
from datetime import UTC, datetime
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal
from unittest.mock import patch
from uuid import UUID, uuid5

from app.services.ifc_step import ifc_guid
from kr_ifc_audit import Floor, Model, Part, Point, Vertical, audit, main

PROJECT = UUID(int=7)
REVISION = UUID(int=8)


def rect(x: float = 0, y: float = 0, size: float = 1) -> list[Point]:
    return [(x, y), (x + size, y), (x + size, y + size), (x, y + size), (x, y)]


def model() -> Model:
    omitted: dict[str, object] = {"count": 0, "without_volume": 0, "volume_m3": 0}
    return {
        "job_id": str(UUID(int=9)),
        "revision_id": str(REVISION),
        "document_id": str(UUID(int=10)),
        "filename": "КР.pdf",
        "source_sha256": "a" * 64,
        "masks_sha256": "b" * 64,
        "generator_version": "test",
        "accepted": False,
        "note": "Синтетический том",
        "grid_release_id": str(UUID(int=11)),
        "views_total": 0,
        "views_seated": 0,
        "reference": None,
        "residual_mm": 0,
        "views": [],
        "floors": [],
        "shapes_m": {},
        "verticals_m": {},
        "excluded": {},
        "slabs_m3": 0,
        "verticals_m3": 0,
        "volume_gap_m3": 0,
        "omitted_beams": omitted,
        "omitted_zones": omitted,
        "omitted_capitals": omitted,
    }


def level(m: Model, key: str, z: int, frame: str = "volume") -> Floor:
    if not any(v["view"] == key for v in m["views"]):
        m["views"].append(
            {
                "view": key,
                "title": "План",
                "common_axes": [3, 3],
                "frame": frame,
                "residual_mm": 5,
                "frame_note": None,
            }
        )
        m["views_total"] += 1
        m["views_seated"] += 1
    floor: Floor = {
        "view": key,
        "floor": None,
        "frame": frame,
        "top_mm": z,
        "slabs": [],
        "verticals": None,
        "vertical_gaps": [],
    }
    m["floors"].append(floor)
    return floor


def slab(m: Model, floor: Floor, top: int, *parts: Part, kind: str = "slab") -> None:
    key = f"{floor['view']}:s1"
    m["shapes_m"][key] = list(parts) or [[rect()]]
    floor["slabs"].append(
        {
            "kind": kind,
            "top_mm": top,
            "thickness_mm": 200,
            "shape": key,
            "area_m2": 1,
            "volume_m3": 0.2,
            "holes": sum(len(p) - 1 for p in parts),
        }
    )


def column(m: Model, floor: Floor, *parts: Part, height: int = 2800) -> Vertical:
    key = floor["view"]
    floor["verticals"] = key
    item: Vertical = {
        "kind": "column",
        "id": "v1",
        "polygons_m": list(parts) or [[rect()]],
        "height_mm": height,
    }
    m["verticals_m"].setdefault(key, []).append(item)
    return item


class AuditTests(unittest.TestCase):
    def test_views_held_and_partial(self) -> None:
        m = model()
        level(m, "1.1", 0)
        level(m, "2", 0)
        level(m, "3", 0)
        floor = level(m, "4", 0)
        column(m, floor).update(counted_share=0.4, height_note="Проверить высоту")
        floor["vertical_gaps"] = [
            {"count": 1, "reason": "Часть без высоты", "volume_gap_m3": None}
        ]
        m["views_total"] += 1
        m["excluded"] = {
            "1.1": ["Стена или колонна без подтверждённой высоты. Нет плиты: 1 шт."],
            "2": ["Край плиты не подтверждён, в модель не вошла: 2 шт."],
            "4": ["Плита без подтверждённой толщины. Причина: 1 шт."],
            "5": ["Вид без отметки. Отметка плиты не найдена"],
        }
        before = deepcopy(m)
        r = audit(m)
        self.assertEqual(m, before)
        self.assertEqual(
            r.summary["no_bodies"], {"height": 1, "edge": 1, "unspecified": 1}
        )
        self.assertEqual(r.summary["excluded_only"], {"elevation": 1})
        self.assertEqual(r.summary["totals"]["described_keys"], 5)
        self.assertEqual(r.summary["totals"]["keys_without_bodies"], 4)
        self.assertEqual(r.summary["views"]["with_bodies"], 1)
        self.assertEqual(r.views[3]["excluded"], m["excluded"]["4"])
        self.assertEqual(r.vertical_gaps[0]["view"], "4")
        self.assertEqual(r.elements[0].notes["counted_share"], 0.4)
        self.assertIsNone(r.elements[0].expected_global_id)

    def test_sheet_key_cannot_identify_all_schemes(self) -> None:
        m = model()
        m["views_total"] = 3
        m["excluded"] = {
            "1": [
                "Схема «А» без контуров.",
                "Схема «Б» без контуров.",
                "Вид без отметки.",
            ],
            "2.3": ["Неизвестная причина"],
        }
        r = audit(m)
        self.assertEqual(r.summary["totals"]["views_total"], 3)
        self.assertEqual(r.summary["keys_without_bodies"], {"mixed": 1, "other": 1})
        self.assertEqual(r.views[0]["reason_codes"], ["elevation", "no_masks"])
        self.assertIsNone(r.views[0]["descriptor"])

    def test_broken_reference_and_inconsistent_frame_are_input_errors(self) -> None:
        m = model()
        floor = level(m, "1.3", 0)
        floor["verticals"] = "missing"
        with self.assertRaisesRegex(ValueError, "1.3.*verticals_m"):
            audit(m)
        floor["frame"] = "building"
        with self.assertRaisesRegex(ValueError, "1.3"):
            audit(m)

    def test_slab_own_level_hole_and_other_frame(self) -> None:
        m = model()
        floor = level(m, "1", 0)
        slab(m, floor, -150, kind="foundation")
        column(m, floor, [rect(0.3, 0.3, 0.2)], [rect(0.1, 0.1, 0.1)])
        slab(m, level(m, "2", 3200), 3000, [rect(), rect(0.25, 0.25, 0.5)])
        slab(m, level(m, "3", 0, "building"), 0)
        r = audit(m, project_id=PROJECT)
        self.assertEqual(r.summary["missing"], {"both": 1, "bottom": 1})
        self.assertEqual(r.summary["totals"]["bases_without_slab_at_level"], 2)
        a, b = r.checks
        self.assertEqual(a.top.slab, "hole")
        self.assertEqual(b.top.coverage, 1)
        self.assertEqual(r.elements[a.top.evidence[0].element].view, "2")
        self.assertEqual(r.elements[b.element].key, "1:v1:2")
        self.assertEqual(r.elements[b.element].bounds_mm, (100, 100, 200, 200))
        self.assertEqual(r.elements[0].bottom_mm, -350)
        path = f"model-ifc/building/masks-{REVISION}-volume/storey/z3200/element/2:s1:1"
        self.assertEqual(
            r.elements[3].expected_global_id, ifc_guid(uuid5(PROJECT, path))
        )

    def test_vertical_neighbour_and_reused_group(self) -> None:
        m = model()
        first = level(m, "1.2", -2800)
        column(m, first)
        slab(m, first, -2800, kind="foundation")
        level(m, "1.2", 0)["verticals"] = first["verticals"]
        r = audit(m, project_id=PROJECT)
        a, b = r.checks
        self.assertEqual((a.missing, b.missing), ("none", "top"))
        self.assertEqual(b.bottom.vertical, "overlap")
        self.assertEqual(b.bottom.slab, "no_slab_at_level")
        self.assertEqual(b.bottom.evidence[0].element, a.element)
        self.assertNotEqual(
            r.elements[a.element].expected_global_id,
            r.elements[b.element].expected_global_id,
        )
        self.assertEqual(r.summary["totals"]["bases_without_slab_at_level"], 1)

    def test_slabs_and_neighbours_do_not_fill_vertical_hole_or_double_area(
        self,
    ) -> None:
        m = model()
        column(m, level(m, "1", 0), [rect(), rect(0.25, 0.25, 0.5)])
        column(m, level(m, "2", -2800), [rect(0.3, 0.3, 0.1)])
        slab(m, level(m, "3", 3000), 3000, [rect(0, 0, 0.25)], [rect(0.75, 0.75, 0.25)])
        column(m, level(m, "4", 2800), [rect(0, 0, 0.25)])
        check = audit(m).checks[0]
        self.assertEqual(check.missing, "bottom")
        self.assertEqual((check.top.slab, check.top.vertical), ("overlap", "overlap"))
        self.assertAlmostEqual(check.top.coverage, 0.125 / 0.75)

    def test_tolerances_and_touch_only(self) -> None:
        m = model()
        slab(m, level(m, "1", 0), -5)
        column(m, level(m, "2", 0), [rect()], [rect(1)], [rect(1.005)], [rect(2)])
        self.assertEqual(audit(m, z_mm=4).summary["missing"], {"both": 4})
        r = audit(m, z_mm=5, xy_mm=5)
        self.assertEqual(
            [c.bottom.slab for c in r.checks], ["overlap", "touch", "near", "outside"]
        )
        self.assertEqual(r.checks[0].bottom.evidence[0].dz_mm, -5)
        self.assertEqual(r.summary["missing"], {"top": 1, "both": 3})
        self.assertEqual(r.summary["missing_exact"], {"both": 4})
        self.assertEqual(audit(m, z_mm=5, xy_mm=4).checks[2].bottom.slab, "outside")
        for invalid in (-1, float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                audit(m, xy_mm=invalid)

    def test_tolerance_does_not_bridge_hole_or_use_same_storey(self) -> None:
        m = model()
        slab(m, level(m, "1", 0), 0, [rect(), rect(0.25, 0.25, 0.5)])
        column(m, level(m, "2", 0), [rect(0.26, 0.26, 0.48)], height=10)
        column(m, level(m, "3", 0), [rect(0.26, 0.26, 0.48)], height=10)
        r = audit(m, z_mm=10, xy_mm=20)
        self.assertEqual(r.summary["missing"], {"both": 2})
        self.assertEqual(r.summary["bottom_slab"], {"hole": 2})
        self.assertEqual(r.summary["top_vertical"], {"none": 2})

    def test_writer_skips_and_invalid_profiles(self) -> None:
        m = model()
        f = level(m, "1", 0)
        column(m, f, [rect(size=0.0001)])
        column(m, f)
        column(m, level(m, "2", 0), height=0)
        slab(m, level(m, "3", 0), 0, [rect(), rect(0.1, 0.1, 0.0001)])
        column(m, level(m, "4", 0), [rect(), rect(2)])
        column(m, level(m, "5", 0))
        r = audit(m, project_id=PROJECT)
        self.assertEqual(
            [e.status for e in r.elements],
            [
                "degenerate_shell",
                "duplicate_key",
                "invalid_depth",
                "dropped_hole",
                "invalid_polygon",
                "ready",
            ],
        )
        self.assertTrue(all(e.expected_global_id is None for e in r.elements[:3]))
        self.assertEqual(r.summary["views"]["writer_skipped_all"], 2)
        self.assertEqual(len(r.checks), 1)
        self.assertEqual(r.checks[0].bottom.slab, "unknown")
        self.assertEqual(r.checks[0].missing, "unknown")
        self.assertEqual(r.summary["totals"]["without_contact"], 0)

    def test_cli_separates_volumes(self) -> None:
        first, second = model(), model()
        second["revision_id"] = str(UUID(int=101))
        slab(first, level(first, "1", 0, "building"), 0)
        column(second, level(second, "1", 0, "building"))
        with TemporaryDirectory() as tmp:
            paths = [Path(tmp) / name for name in ("one.json", "two.json")]
            for path, data in zip(paths, [first, second], strict=True):
                path.write_text(json.dumps(data), encoding="utf8")
            with (
                patch("sys.argv", ["audit", *map(str, paths)]),
                redirect_stdout(io.StringIO()) as out,
            ):
                main()
            result = json.loads(out.getvalue())
            self.assertEqual(result["summary"]["missing"], {"both": 1})
            self.assertEqual(result["models"][1]["elements"][0]["key"], "1:v1:1")
            self.assertEqual(paths[0].read_text(encoding="utf8"), json.dumps(first))

    @unittest.skipUnless(
        find_spec("pydantic"), "Для сравнения с экспортёром нужен Pydantic v2"
    )
    def test_real_contract_and_exporter(self) -> None:
        from app.contracts.cad_slab_preview import CadSheetBuildingRead
        from app.services.cad_mask_ifc import plan_masks
        from app.services.model_ifc import model_ifc

        m = model()
        f = level(m, "1", 0)
        slab(m, f, -150, [rect(), rect(0.25, 0.25, 0.5)], [rect(2)])
        column(m, f)
        level(m, "1", 3000)["verticals"] = f["verticals"]
        column(m, level(m, "2", 0, "building"))
        source = CadSheetBuildingRead.model_validate(m)
        report = audit(json.loads(source.model_dump_json()), project_id=PROJECT)
        frames: tuple[Literal["volume", "building"], ...] = ("volume", "building")
        for frame in frames:
            plan = plan_masks(source, frame)
            stream = io.BytesIO()
            model_ifc(
                plan.buildings,
                stream,
                project_id=PROJECT,
                project_name="Тест",
                moment=datetime(2026, 12, 26, tzinfo=UTC),
            )
            ids = re.findall(
                r"=IFC(?:SLAB|COLUMN)\('([^']+)'", stream.getvalue().decode()
            )
            expected = [
                e.expected_global_id for e in report.elements if e.frame == frame
            ]
            self.assertCountEqual(ids, expected)
