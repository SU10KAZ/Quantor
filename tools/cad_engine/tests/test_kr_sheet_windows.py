"""Синтетические векторные листы в памяти, без внешних шрифтов и PDF."""

import unittest

import pymupdf
from kr_sheet_windows import detect

_FONT = pymupdf.Font("helv")
_TITLE = "Схема расположения плит перекрытия"


def _page(doc: pymupdf.Document, turn: int = 0) -> pymupdf.Page:
    w, h = (900, 1400) if turn % 180 else (1400, 900)
    page = doc.new_page(width=w, height=h)
    page.set_rotation(turn)
    page.insert_font(fontname="Synthetic", fontbuffer=_FONT.buffer)
    return page


def _title(page: pymupdf.Page, x: float, y: float, text: str = _TITLE) -> None:
    start = x - _FONT.text_length(text, fontsize=11) / 2
    page.insert_text(
        pymupdf.Point(start, y) * page.derotation_matrix,
        text,
        fontsize=11,
        rotate=page.rotation,
        fontname="Synthetic",
    )


def _plans(page: pymupdf.Page, *boxes: tuple[int, int, int, int]) -> None:
    # Все планы входят в один путь PDF с общим габаритом.
    shape = page.new_shape()
    m = page.derotation_matrix
    for x0, y0, x1, y1 in boxes:
        for i in range(5):
            x = x0 + i * (x1 - x0) / 4
            y = y0 + i * (y1 - y0) / 4
            shape.draw_line(pymupdf.Point(x, y0) * m, pymupdf.Point(x, y1) * m)
            shape.draw_line(pymupdf.Point(x0, y) * m, pymupdf.Point(x1, y) * m)
    shape.finish(closePath=False)
    shape.commit()


class TestSheetWindows(unittest.TestCase):
    def setUp(self) -> None:
        self.doc = pymupdf.open()
        self.addCleanup(self.doc.close)

    def test_rows_and_uneven_gutters_in_visual_coordinates(self) -> None:
        for turn in (0, 90, 180, 270):
            with self.subTest(turn=turn):
                self._check_rows(turn)

    def _check_rows(self, turn: int) -> None:
        page = _page(self.doc, turn)
        _title(page, 670, 510, "План несущих стен")
        _title(page, 910, 60)
        _title(page, 390, 45)
        _title(page, 1180, 820)
        _plans(page, (45, 100, 755, 375), (790, 110, 1030, 325), (300, 575, 980, 775))
        page.draw_rect(pymupdf.Rect(10, 10, 1390, 890) * page.derotation_matrix)
        page.draw_rect(pymupdf.Rect(1000, 745, 1390, 890) * page.derotation_matrix)

        left, right, lower = detect(page)
        assert page.rotation == turn
        for window in (left, right, lower):
            x, y, u, v = window
            assert 0 <= x < u <= 1 and 0 <= y < v <= 1
        # Середина между заголовками (650) отрезала бы часть левого плана.
        assert left[0] <= 45 / 1400 and 755 / 1400 <= left[2] <= right[0] <= 790 / 1400
        assert 1030 / 1400 <= right[2] < 1100 / 1400
        assert left[1] < 45 / 900 and right[1] < 60 / 900
        assert 325 / 900 <= right[3] < 375 / 900 <= left[3] < 420 / 900
        assert 460 / 900 < lower[1] < 510 / 900 and lower[3] >= 775 / 900
        assert 250 / 1400 < lower[0] <= 300 / 1400
        assert 980 / 1400 <= lower[2] < 1000 / 1400

    def test_rotate_whole_composed_sheet(self) -> None:
        page = _page(self.doc)
        _title(page, 250, 40)
        _title(page, 1110, 40)
        _plans(page, (70, 90, 450, 700), (905, 90, 1280, 650))
        first, second = detect(page)
        assert first[2] < 0.36 and second[0] > 0.6
        page.set_rotation(90)
        top, bottom = detect(page)
        for original, rotated in ((first, top), (second, bottom)):
            x, y, u, v = original
            expected = [1 - v, x, 1 - y, u]
            for actual, value in zip(rotated, expected, strict=True):
                self.assertAlmostEqual(actual, value, delta=1e-6)

    def test_plan_near_bottom_right_is_not_a_stamp(self) -> None:
        page = _page(self.doc)
        for x in (360, 1060):
            for y in (50, 470):
                _title(page, x, y)
        _plans(
            page,
            (70, 110, 675, 385),
            (765, 110, 1360, 410),
            (70, 535, 645, 850),
            (780, 530, 1360, 855),
        )
        _, _, left, right = detect(page)
        assert left[2] < right[0] <= 780 / 1400
        assert right[2] >= 1360 / 1400 and right[3] >= 855 / 900

    def test_single_plan_below_margin_with_stamp_and_notes(self) -> None:
        page = _page(self.doc)
        _title(page, 725, 250, "СХЕМА   РАСПОЛОЖЕНИЯ вертикальных конструкций")
        _plans(page, (185, 320, 1265, 697), (980, 700, 1380, 885))
        _title(page, 1150, 745)
        page.draw_rect((20, 20, 1380, 885))
        (window,) = detect(page)
        assert window[1] < 250 / 900 and 697 / 900 <= window[3] <= 700 / 900
        assert window[0] <= 185 / 1400 and window[2] >= 1265 / 1400

    def test_unrelated_title(self) -> None:
        for text in (
            "Разрез 1-1",
            "См. схему расположения плит",
            "Схема расположения листов",
            "План",
        ):
            with self.subTest(text=text):
                page = _page(self.doc)
                _title(page, 600, 70, text)
                _plans(page, (100, 120, 1100, 745))
                assert detect(page) == []

    def test_title_only_in_stamp(self) -> None:
        page = _page(self.doc)
        _title(page, 1160, 725)
        _plans(page, (60, 100, 1220, 620), (930, 750, 1380, 885))
        assert detect(page) == []

    def test_heading_without_supported_drawing(self) -> None:
        page = _page(self.doc)
        _title(page, 645, 50)
        assert detect(page) == []
        page.draw_rect((20, 20, 1380, 885))
        page.draw_line((475, 55), (830, 55))
        _plans(page, (920, 150, 1280, 620))
        assert detect(page) == []

    def test_two_headings_over_one_continuous_drawing(self) -> None:
        page = _page(self.doc)
        _title(page, 360, 45)
        _title(page, 955, 50, "План несущих стен")
        _plans(page, (50, 110, 1300, 700))
        assert detect(page) == []

    def test_two_possible_drawings_below_one_title(self) -> None:
        page = _page(self.doc)
        _title(page, 480, 50)
        _plans(page, (170, 100, 860, 310), (200, 360, 815, 795))
        assert detect(page) == []
