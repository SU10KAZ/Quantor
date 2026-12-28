"""Предложение разбиения листа с несколькими заголовками в один ряд."""

import itertools
import re

import pymupdf


def columns(centres):
    """Вход в долях повёрнутого листа. Не угадываем колонки при нескольких рядах."""
    if len(centres) < 2 or len(centres) > 6:
        return []
    xs, ys = zip(*sorted(centres), strict=True)
    if (
        min(ys) < 0
        or max(ys) > 0.22
        or max(ys) - min(ys) > 0.05
        or min(xs) < 0
        or max(xs) > 1
    ):
        return []
    cuts = [0.0]
    for a, b in itertools.pairwise(xs):
        if b - a < 0.12:
            return []
        cuts.append((a + b) / 2)
    cuts.append(1.0)
    return [[a, 0.0, b, 1.0] for a, b in itertools.pairwise(cuts)]


def detect(page):
    centres = []
    for block in page.get_text("dict", flags=0)["blocks"]:
        for line in block.get("lines", []):
            title = " ".join("".join(s["text"] for s in line["spans"]).split())
            if re.match(
                r"^(?:схема расположения|план несущих)\b", title, re.IGNORECASE
            ):
                r = pymupdf.Rect(line["bbox"]) * page.rotation_matrix
                x, y = (
                    (r.x0 + r.x1) / 2 / page.rect.width,
                    (r.y0 + r.y1) / 2 / page.rect.height,
                )
                if y < 0.8:
                    centres.append((x, y))
    return columns(centres)
