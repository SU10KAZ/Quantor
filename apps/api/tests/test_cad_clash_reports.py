"""Отчёты о коллизиях для проектировщика: HTML и BCF 2.1. Данные синтетические."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from datetime import UTC, datetime
from html.parser import HTMLParser
from io import BytesIO
from uuid import UUID
from zipfile import ZipFile

import pytest

from app.contracts.cad_clashes import (
    ClashHoldEntryRead,
    ClashInputSnapshotRead,
    ClashItemRead,
    ClashReportRead,
    ClashSeverity,
    ClashSkippedCheckRead,
    ClashSummaryRead,
    ClashType,
    HoldReason,
)
from app.services.cad_clash_report_bcf import build_clash_report_bcfzip
from app.services.cad_clash_report_html import render_clash_report_html

COMPUTED_AT = datetime(2026, 12, 31, 9, 30, tzinfo=UTC)
GUID_AR = "0aBcDeFgHiJkLmNoPqRs$1"
GUID_KR = "3ZyXwVuTsRqPoNmLkJiH_2"
PAYLOADS = ("<script>alert(1)</script>", "<img onerror=x>", '" onclick="y')
ATTACK = " ".join((*PAYLOADS, "https://evil.example/x"))


class _Scan(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.tags: list[str] = []
        self.attrs: set[str] = set()
        self.ids: list[str] = []
        self.links: list[str] = []
        self.text = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self.tags.append(tag)
        for name, value in attrs:
            self.attrs.add(name)
            if name == "id":
                self.ids.append(value or "")
            if name == "href":
                self.links.append(value or "")

    def handle_data(self, data: str) -> None:
        self.text += data


def _scan(page: str) -> _Scan:
    scan = _Scan()
    scan.feed(page)
    scan.close()
    return scan


def _clash(number: int = 1, **changes: object) -> ClashItemRead:
    fields: dict[str, object] = {
        "clash_id": f"CL-{number:04d}",
        "clash_fingerprint": f"{number:024x}",
        "clash_type": ClashType.MASONRY_IN_KR_CONCRETE,
        "severity": ClashSeverity.MAJOR,
        "floor_label": "Этаж 2",
        "group_key": "group-a",
        "elevation_mm": 3000,
        "ar_sheet_ref": "ar-rev:1:plan",
        "kr_sheet_ref": "kr-rev:2:plan",
        "axes_label": "1/А",
        "cx_mm": 12_000.0,
        "cy_mm": -4_500.0,
        "bbox_mm": (11_000.0, -4_600.0, 13_000.0, -4_400.0),
        "area_m2": 0.4,
        "description": "Кладка пересекает бетон КР",
        "recommendation": "Согласуйте границы кладки.",
    }
    return ClashItemRead.model_validate(fields | changes)


def _hold(text: str = "Недостаточно общих марок осей") -> ClashHoldEntryRead:
    return ClashHoldEntryRead(
        floor_label="Этаж 3",
        group_key="group-a",
        elevation_mm=None,
        ar_sheet_ref=None,
        kr_sheet_ref=None,
        reason=HoldReason.AXES_TOO_FEW,
        detail=text,
    )


def _skipped(text: str = "Нет данных о лестницах") -> ClashSkippedCheckRead:
    return ClashSkippedCheckRead(
        floor_label="Этаж 2",
        group_key="group-a",
        elevation_mm=3000,
        ar_sheet_ref=None,
        kr_sheet_ref=None,
        clash_type=ClashType.STAIR_OPENING_MISMATCH,
        detail=text,
    )


def _report(
    *clashes: ClashItemRead,
    holds: tuple[ClashHoldEntryRead, ...] = (),
    skipped: tuple[ClashSkippedCheckRead, ...] = (),
    notes: tuple[str, ...] = (),
    computed_at: datetime | None = COMPUTED_AT,
) -> ClashReportRead:
    return ClashReportRead(
        project_id=UUID(int=1),
        computed_at=computed_at,
        inputs=ClashInputSnapshotRead(),
        summary=ClashSummaryRead(
            proven_floors=1,
            held_floors=len(holds),
            confirmed=len(clashes) if clashes or not holds else None,
            by_type=dict.fromkeys(ClashType, None if holds else 0),
            by_severity={s: sum(c.severity == s for c in clashes) for s in ClashSeverity},
        ),
        clashes=list(clashes),
        holds=list(holds),
        skipped_checks=list(skipped),
        notes=list(notes),
    )


def _files(data: bytes) -> dict[str, bytes]:
    with ZipFile(BytesIO(data)) as archive:
        assert archive.testzip() is None
        names = archive.namelist()
        assert len(names) == len(set(names))
        return {name: archive.read(name) for name in names}


def _parts(clash: ClashItemRead) -> tuple[ET.Element, ET.Element]:
    files = _files(build_clash_report_bcfzip(_report(clash)))
    markup = next(data for name, data in files.items() if name.endswith("/markup.bcf"))
    view = next(data for name, data in files.items() if name.endswith("/viewpoint.bcfv"))
    return ET.XML(markup), ET.XML(view)


def _labels(markup: ET.Element) -> list[str | None]:
    return [node.text for node in markup.findall("Topic/Labels")]


def test_html_escapes_every_untrusted_string() -> None:
    clash = _clash(
        floor_label=ATTACK,
        group_key=ATTACK,
        axes_label=ATTACK,
        ar_sheet_ref=ATTACK,
        kr_sheet_ref=ATTACK,
        description=ATTACK,
        recommendation=ATTACK,
    )
    report = _report(clash, holds=(_hold(ATTACK),), skipped=(_skipped(ATTACK),), notes=(ATTACK,))
    page = render_clash_report_html(report, project_label=ATTACK)

    assert "<script" not in page.lower()
    assert "<img" not in page.lower()
    assert '" onclick="' not in page
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in page
    scan = _scan(page)
    assert not {"script", "img", "iframe", "link", "object"} & set(scan.tags)
    assert not [name for name in scan.attrs if name.startswith("on")]
    # Читатель видит исходный текст целиком, в том числе адрес.
    assert scan.text.count(ATTACK) >= 10


def test_html_is_offline_even_when_data_contains_url() -> None:
    page = render_clash_report_html(_report(_clash(description=ATTACK), notes=(ATTACK,)))
    lowered = page.lower()
    for token in ("http://", "https://", 'src="http', "url(", "@import"):
        assert token not in lowered
    assert "src" not in _scan(page).attrs


def test_html_has_svg_warning_disclaimer_and_working_anchors() -> None:
    clashes = (_clash(1), _clash(2, clash_type=ClashType.DOOR_IN_KR_CONCRETE))
    page = render_clash_report_html(_report(*clashes, holds=(_hold(),), skipped=(_skipped(),)))
    scan = _scan(page)

    assert scan.tags.count("svg") == 2
    for kind in ("kr", "ar", "masonry", "clash"):
        assert f'class="{kind}"' in page
    assert "не является полной проверкой объекта" in scan.text
    assert "Не сверено (HOLD): 1" in scan.text
    assert "Не сверено (HOLD_DO_NOT_GUESS)" in scan.text
    assert "Пропущенные проверки (SKIPPED_NO_INPUT)" in scan.text
    assert HoldReason.AXES_TOO_FEW.value in scan.text
    assert "submission_ready=false" in scan.text
    assert "31.12.2026 09:30 UTC" in scan.text
    assert scan.text.count("Ответ проектировщика") == 2
    assert "@media print" in page
    assert len(scan.ids) == len(set(scan.ids))
    assert "#clash-CL-0001" in scan.links
    assert {link.removeprefix("#") for link in scan.links} <= set(scan.ids)


def test_html_without_gaps_has_no_warning() -> None:
    page = render_clash_report_html(_report(_clash()))
    assert "не является полной проверкой объекта" not in page
    assert "submission_ready=false" in page


def test_html_does_not_show_unknown_counts_as_zero() -> None:
    text = _scan(render_clash_report_html(_report(holds=(_hold(),)))).text
    assert "Подтверждено коллизийне определено" in text
    assert "(blocker)не определено" in text


@pytest.mark.parametrize(
    ("box", "expected"),
    [
        (None, "Габарит коллизии на плане не определён"),
        ((5.0, 5.0, 5.0, 5.0), "0 × 0 мм"),
        ((0.0, 0.0, 90_000.0, 1.0), "90000 × 1 мм"),
    ],
)
def test_html_svg_survives_missing_and_degenerate_box(
    box: tuple[float, float, float, float] | None, expected: str
) -> None:
    page = render_clash_report_html(_report(_clash(bbox_mm=box)))
    scan = _scan(page)
    assert scan.tags.count("svg") == 1
    assert expected in scan.text
    assert '="nan"' not in page
    assert '="inf"' not in page


def test_html_shows_blocked_shaft_in_square_metres() -> None:
    kind = ClashType.SHAFT_BLOCKED_BY_SLAB
    area = _clash(1, clash_type=kind, measured_value=0.25, tolerance_value=0.01)
    shift = _clash(2, clash_type=kind, measured_value=80, tolerance_value=50)
    text = _scan(render_clash_report_html(_report(area, shift))).text
    assert "0,25 м² (порог 0,01 м²)" in text
    assert "80 мм (порог 50 мм)" in text


def test_bcf_structure_follows_version_2_1() -> None:
    report = _report(
        _clash(1, global_id_ar=GUID_AR), _clash(2), holds=(_hold(),), skipped=(_skipped(),)
    )
    files = _files(build_clash_report_bcfzip(report, project_label=ATTACK))

    # Две темы по два файла и версия: несверенное и пропущенное темами не становится.
    assert len(files) == 5
    assert not [name for name in files if name.lower().endswith(".png")]
    trees = {name: ET.XML(data) for name, data in files.items()}
    version = trees["bcf.version"]
    assert version.get("VersionId") == "2.1"
    assert version.findtext("DetailedVersion") == "2.1"
    for name, root in trees.items():
        if not name.endswith("/markup.bcf"):
            continue
        folder = name.partition("/")[0]
        topic = root.find("Topic")
        assert topic is not None
        assert topic.get("Guid") == folder == str(UUID(folder))
        assert topic.get("TopicType") == "Clash"
        assert topic.get("TopicStatus") == "Open"
        assert list(dict.fromkeys(child.tag for child in topic)) == [
            "ReferenceLink",
            "Title",
            "Priority",
            "Labels",
            "CreationDate",
            "CreationAuthor",
            "Description",
        ]
        assert topic.findtext("CreationDate") == "2026-12-31T09:30:00Z"
        description = topic.findtext("Description") or ""
        assert ATTACK in description
        assert "submission_ready=false" in description
        assert "Не сверено (HOLD): 1" in description
        assert root.findtext("Viewpoints/Viewpoint") == "viewpoint.bcfv"
        assert root.find("Viewpoints/Snapshot") is None
        view = root.find("Viewpoints")
        assert view is not None
        assert view.get("Guid") == trees[f"{folder}/viewpoint.bcfv"].get("Guid")


def test_bcf_export_is_deterministic() -> None:
    first, second = _clash(1), _clash(2)
    data = build_clash_report_bcfzip(_report(first, second))
    assert build_clash_report_bcfzip(_report(first, second)) == data
    assert build_clash_report_bcfzip(_report(second, first)) == data

    # Тема держится за отпечаток, а не за номер и текст.
    renamed = _clash(7, clash_fingerprint=first.clash_fingerprint, description="Другой текст")
    topics = {name.partition("/")[0] for name in _files(data)}
    renamed_topic = _parts(renamed)[0].find("Topic")
    assert renamed_topic is not None
    assert renamed_topic.get("Guid") in topics


def test_bcf_without_computed_at_stays_deterministic() -> None:
    report = _report(_clash(), computed_at=None)
    data = build_clash_report_bcfzip(report)
    assert build_clash_report_bcfzip(report) == data
    assert any("дата темы условная".encode() in content for content in _files(data).values())


def test_bcf_repeated_fingerprint_keeps_both_topics() -> None:
    same = _clash(2, clash_fingerprint=_clash(1).clash_fingerprint)
    assert len(_files(build_clash_report_bcfzip(_report(_clash(1), same)))) == 5


def test_bcf_selects_only_valid_guids() -> None:
    markup, view = _parts(_clash(global_id_ar=GUID_AR, global_id_kr=GUID_KR))
    selected = view.findall("Components/Selection/Component")
    assert [node.get("IfcGuid") for node in selected] == [GUID_AR, GUID_KR]
    assert "no-ifc-globalid" not in _labels(markup)

    # model_copy обходит проверку контракта: выгрузка проверяет идентификатор сама.
    mixed = _clash(global_id_ar=GUID_AR).model_copy(update={"global_id_kr": "bogus"})
    markup, view = _parts(mixed)
    selected = view.findall("Components/Selection/Component")
    assert [node.get("IfcGuid") for node in selected] == [GUID_AR]
    assert "no-ifc-globalid" not in _labels(markup)


@pytest.mark.parametrize("guid", [None, "bogus", "4" + GUID_AR[1:], GUID_AR + "\n"])
def test_bcf_without_valid_guid_has_label_and_no_selection(guid: str | None) -> None:
    markup, view = _parts(_clash().model_copy(update={"global_id_ar": guid}))
    assert view.find("Components") is None
    assert "no-ifc-globalid" in _labels(markup)


def test_bcf_camera_looks_down_at_clash_in_metres() -> None:
    camera = _parts(_clash())[1].find("OrthogonalCamera")
    assert camera is not None
    vectors = {
        node.tag: [float(axis.text or "nan") for axis in node] for node in camera if len(node)
    }
    assert vectors == {
        "CameraViewPoint": [12.0, -4.5, 8.0],
        "CameraDirection": [0.0, 0.0, -1.0],
        "CameraUpVector": [0.0, 1.0, 0.0],
    }
    assert float(camera.findtext("ViewToWorldScale") or "nan") == 5.0


@pytest.mark.parametrize("value", [None, float("nan"), float("inf")])
def test_bcf_omits_camera_without_coordinates(value: float | None) -> None:
    clash = _clash().model_copy(update={"cx_mm": value})
    view = _parts(clash)[1]
    assert view.find("OrthogonalCamera") is None
    text = ET.tostring(view, encoding="unicode").lower()
    assert ">nan<" not in text
    assert ">inf<" not in text


def test_bcf_replaces_characters_forbidden_in_xml() -> None:
    markup, _ = _parts(_clash(floor_label="Этаж\x00\x0b 2"))
    assert "Этаж\ufffd\ufffd 2" in (markup.findtext("Topic/Title") or "")


def test_bcf_without_clashes_contains_only_version() -> None:
    assert list(_files(build_clash_report_bcfzip(_report(holds=(_hold(),))))) == ["bcf.version"]
