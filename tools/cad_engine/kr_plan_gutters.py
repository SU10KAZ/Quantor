"""Границы видов по заголовкам и свободным полосам на повёрнутом чертеже."""

import itertools
import re

import numpy as np
import pymupdf


def headings(page):
    titles = []
    for block in page.get_text("dict", flags=0)["blocks"]:
        for line in block.get("lines", []):
            s = " ".join("".join(i["text"] for i in line["spans"]).split())
            if not re.search(
                r"\b(?:схема расположения|план несущих)", s, re.IGNORECASE
            ) or re.match(r"^(?:лист\s|\d+\.)", s, re.IGNORECASE):
                continue
            r = pymupdf.Rect(line["bbox"]) * page.rotation_matrix
            x, y = (r.x0 + r.x1) / 2 / page.rect.width, r.y0 / page.rect.height
            if r.width / page.rect.width > 0.065 and 0 < y < 0.81:
                titles.append((x, y, s))
    return sorted(titles, key=lambda a: a[1])


def part(signal, lo, hi, centre):
    n = len(signal)
    left = max(0, int(lo * n))
    right = min(n, int(hi * n))
    if left >= right:
        return centre
    score = signal[left:right] + 0.07 * np.abs(np.arange(left, right) / n - centre)
    return (left + int(score.argmin())) / n


def detect(page):
    labels = headings(page)
    if not 2 <= len(labels) <= 9:
        return []
    bands = []
    for heading in labels:
        if not bands or heading[1] - bands[-1][0][1] > 0.068:
            bands.append([])
        bands[-1].append(heading)
    z = 1450 / max(page.rect.width, page.rect.height)
    pix = page.get_pixmap(
        matrix=pymupdf.Matrix(z, z), colorspace=pymupdf.csGRAY, annots=False
    )
    ink = (
        np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width) < 226
    )
    h, w = ink.shape

    def smooth(signal):
        return np.convolve(signal, np.ones(6) / 6, mode="same")

    out = []
    for i, band in enumerate(bands):
        top = max(0.002, band[0][1] - 0.014)
        end = bands[i + 1][0][1] - 0.006 if i + 1 < len(bands) else 0.99
        if end - top < 0.115:
            continue
        row = sorted(band)
        col = smooth(ink[int((top + 0.022) * h) : int(end * h), :].mean(axis=0))
        cuts = [0.015]
        for (x, _, _), (xx, _, _) in itertools.pairwise(row):
            if xx - x < 0.11:
                return []
            cuts.append(
                part(col, x + 0.2 * (xx - x), xx - 0.2 * (xx - x), (x + xx) / 2)
            )
        cuts.append(0.995)
        for j, (cx, cy, title) in enumerate(row):
            l, r = cuts[j : j + 2]
            if re.search("стальн|лестниц|балок|арматур", title, re.IGNORECASE):
                continue
            local = smooth(
                ink[:, int((l + 0.005) * w) : int((r - 0.005) * w)].mean(axis=1)
            )
            bottom = end
            for b in range(int((cy + 0.14) * h), int((end - 0.016) * h)):
                if local[b : b + int(0.014 * h)].max() < 0.004:
                    bottom = b / h + 0.009
                    break
            if bottom - top < 0.13:
                continue
            vertical = smooth(ink[int(top * h) : int(bottom * h), :].mean(axis=0))
            if j == len(row) - 1:
                r = part(
                    vertical,
                    min(0.97, cx + 0.35 * (r - l)),
                    0.999,
                    min(0.985, cx + 0.52 * (r - l)),
                )
            if r - l > 0.10:
                out.append([l, top, r, bottom])
    return out
