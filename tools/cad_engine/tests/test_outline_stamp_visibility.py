"""Смешанная команда создана в одном BT с несколькими матрицами текста."""

from dataclasses import replace

import outline_stamp_visibility as trial
import pymupdf as pdf
import pytest
from outline_stamp_identity import inspect_page
from test_outline_stamp_identity import CODE, cover, stamp, write


def mixed(
    doc: pdf.Document,
    extra: str = "Far Away",
    x: int = 500,
    y: int = 500,
    before: bytes = b"",
    after: bytes = b"",
    matrix: bytes = b"1 0 0 1",
) -> pdf.Page:
    page = stamp(doc)
    write(page, x, y, extra)
    a, b = page.get_contents()[-2:]
    first = doc.xref_stream(a).split(b"ET")[0]
    second = doc.xref_stream(b).split(b"BT")[1].replace(b"1 0 0 1", matrix)
    doc.update_stream(a, b"q\n" + before + first + second + after + b"\nQ")
    doc.update_stream(b, b"")
    return page


@pytest.mark.parametrize("angle", [0, 90, 180, 270])
def test_separate(angle: int) -> None:
    with pdf.open() as doc:
        page = mixed(doc)
        if angle:
            page.set_rotation(360 - angle)
            page.remove_rotation()
            page.set_rotation(angle)
        prior = inspect_page(page)
        assert prior.hold == trial.MIXED
        outcome = trial.recheck(page, prior)
        assert outcome.hold is None
        assert outcome.outsiders == 8 and outcome.spaces == 1
        assert outcome.checked == len(prior.positions) + 8


@pytest.mark.parametrize("clip", [b"0 0 20 20 re W n\n", b"0 0 850 700 re W n\n"])
def test_clip(clip: bytes) -> None:
    with pdf.open() as doc:
        page = mixed(doc, before=clip)
        prior = inspect_page(page)
        assert prior.hold == trial.MIXED
        assert trial.recheck(page, prior).hold == "clip_or_group"


def test_outsider_matrix() -> None:
    with pdf.open() as doc:
        page = mixed(doc, matrix=b"1 0.1 0 1")
        prior = inspect_page(page)
        assert prior.hold == trial.MIXED
        assert trial.recheck(page, prior).hold == "matrix"


def test_white_overpaint() -> None:
    with pdf.open() as doc:
        page = mixed(doc)
        a = page.add_rect_annot((120, 108, 155, 124))
        a.set_colors(fill=(1, 1, 1))
        a.update()
        prior = inspect_page(page)
        assert prior.hold is not None
        assert trial.recheck(page, prior).hold is not None


@pytest.mark.parametrize("change", ["different", "duplicate", "wrap", "hidden", "divider", "gap"])
def test_unchanged(change: str) -> None:
    with pdf.open() as doc:
        page = stamp(doc, change=change)
        prior = inspect_page(page)
        assert prior.hold and prior.hold != trial.MIXED
        assert trial.recheck(page, prior) == trial.Trial(prior.hold, prior.hold)


@pytest.mark.parametrize(
    ("key", "reason"),
    [
        ("_LIMIT", "mixed_budget"),
        ("_PIXELS", "roi_budget_or_edge"),
        ("_OPERATIONS", "operation_budget"),
    ],
)
def test_limits(monkeypatch: pytest.MonkeyPatch, key: str, reason: str) -> None:
    with pdf.open() as doc:
        page = mixed(doc)
        prior = inspect_page(page)
        monkeypatch.setattr(trial, key, 1)
        assert trial.recheck(page, prior).hold == reason


def test_provenance() -> None:
    with pdf.open() as doc:
        page = mixed(doc)
        prior = inspect_page(page)
        assert trial.recheck(page, replace(prior, positions=prior.positions[1:])).hold == "snapshot"


def test_wrong_font(monkeypatch: pytest.MonkeyPatch) -> None:
    with pdf.open() as doc:
        page = mixed(doc)
        prior = inspect_page(page)
        monkeypatch.setattr(trial, "_fonts", lambda _: set())
        assert trial.recheck(page, prior).hold == "font_digest"


def test_foreign_gid() -> None:
    with pdf.open() as doc:
        page = mixed(doc)
        ref = page.get_contents()[-2]
        data = doc.xref_stream(ref)
        index = data.rindex(b"<") + 1
        doc.update_stream(ref, data[:index] + b"0000" + data[index + 4 :])
        prior = inspect_page(page)
        assert prior.hold == trial.MIXED
        assert trial.recheck(page, prior).hold == "gid"


def test_nearby_ink_outside_title_band() -> None:
    with pdf.open() as doc:
        page = cover(doc, CODE)
        write(page, 105, 166, "7 away")
        a, _, b = page.get_contents()[-3:]
        doc.update_stream(
            a, doc.xref_stream(a).split(b"ET")[0] + doc.xref_stream(b).split(b"BT")[1]
        )
        doc.update_stream(b, b"")
        prior = inspect_page(page, cover=True)
        assert prior.hold == trial.MIXED
        assert trial.recheck(page, prior, cover=True).hold == "foreign_ink"


def test_competing_fragment() -> None:
    with pdf.open() as doc:
        page = mixed(doc, "91/62")
        prior = inspect_page(page)
        assert prior.hold == trial.MIXED
        assert trial.recheck(page, prior).hold == "competing_fragment"


def test_transparent() -> None:
    with pdf.open() as doc:
        page = mixed(doc)
        ref = page.get_contents()[-2]
        opacity = page._set_opacity(ca=0.5)
        doc.update_stream(ref, f"/{opacity} gs\n".encode() + doc.xref_stream(ref))
        prior = inspect_page(page)
        assert page.get_texttrace()[-1]["opacity"] == 0.5
        assert trial.recheck(page, prior).hold is not None


def test_mixed_does_not_override_overlap() -> None:
    with pdf.open() as doc:
        page = mixed(doc)
        ref = page.get_contents()[-2]
        data = doc.xref_stream(ref)
        start = data.index(b"1 0 0 1 ") + len(b"1 0 0 1 ")
        end = data.index(b" ", start)
        shifted = str(float(data[start:end]) - 0.15).encode()
        doc.update_stream(ref, data[:start] + shifted + data[end:])
        prior = inspect_page(page)
        assert prior.hold == trial.MIXED
        assert trial.recheck(page, prior).hold == "overlap"
