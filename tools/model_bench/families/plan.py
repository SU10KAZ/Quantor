"""Чтение чертежа: по какой линии питается прибор и какой у него знак."""

import random
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw, ImageFilter, ImageFont
from tools.model_bench.families.base import Truth

FONT = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
KINDS = ["крест", "плюс", "точка", "черта"]

TASK = """# Задача

`plan.png` — скан схемы. Слева щиты Щ1, Щ2, …; от каждого идут линии к приборам (кружки с \
подписью К-NN справа от
кружка). Линии одного цвета. Правила чтения:

- пересечение без точки — линии не соединены, каждая идёт прямо;
- жирная точка на линии — ответвление, все её ветви одной линии;
- знак внутри кружка прибора: «крест» (×), «плюс» (+), «точка» (•), «черта» (одна горизонтальная \
линия).

Кружки без подписи — посторонние, в ответ их не включать.

Ответ — только JSON: `{"К-01": {"panel": "Щ3", "kind": "крест"}, ...}` — все приборы с подписью.
"""


def _glyph(draw: ImageDraw.ImageDraw, x: int, y: int, kind: str) -> None:
    r, k = 9, 5
    draw.ellipse((x - r, y - r, x + r, y + r), fill=255, outline=40, width=2)
    if kind == "крест":
        draw.line((x - k, y - k, x + k, y + k), fill=40, width=2)
        draw.line((x - k, y + k, x + k, y - k), fill=40, width=2)
    elif kind == "плюс":
        draw.line((x - k, y, x + k, y), fill=40, width=2)
        draw.line((x, y - k, x, y + k), fill=40, width=2)
    elif kind == "точка":
        draw.ellipse((x - 3, y - 3, x + 3, y + 3), fill=40)
    else:
        draw.line((x - k, y, x + k, y), fill=40, width=2)


def generate(work: Path, seed: int, level: int) -> Truth:
    rng = random.Random(f"plan-{seed}-{level}")  # noqa: S311 — воспроизводимые задачи, не криптография
    cables = 14 + 10 * level
    rows = cables * 4
    step = 12
    height, width = rows * step + 120, 1500 + 24 * cables
    image = Image.new("L", (width, height), 255)
    draw = ImageDraw.Draw(image)
    font = ImageFont.truetype(FONT, 13)
    # Каждая горизонталь и вертикаль занята одной линией: наложений нет, только пересечения.
    ys = rng.sample(range(rows), cables * 4)
    lanes = rng.sample(range(cables * 2), cables * 2)
    lane_step = (width - 560) // (cables * 2)
    panels = 4 + level
    truth: dict[str, dict[str, str]] = {}
    labels = rng.sample(range(1, max(100, cables * 2 + 1)), cables * 2)
    ports = sorted(ys[:cables])
    middle = ys[cables:]
    for i, port in enumerate(ports):
        panel = f"Щ{i * panels // cables + 1}"
        xa, xb = (260 + lane_step * lanes[2 * i + j] for j in range(2))
        y0, y1, y2, y3 = (60 + step * v for v in (port, *middle[3 * i : 3 * i + 3]))
        end = width - 170 - rng.randint(0, 60)
        path = [(130, y0), (xa, y0), (xa, y1), (xb, y1), (xb, y2), (end, y2)]
        draw.line(path, fill=70, width=2)
        ends = [(end, y2)]
        if i % 3 != 2:  # ответвление от второй вертикали
            draw.line([(xb, y1), (xb, y3)], fill=70, width=2)
            branch = width - 170 - rng.randint(0, 60)
            draw.line([(xb, y3), (branch, y3)], fill=70, width=2)
            for y in sorted((y1, y2, y3))[1:2]:
                draw.ellipse((xb - 4, y - 4, xb + 4, y + 4), fill=40)
            ends.append((branch, y3))
        for x, y in ends:
            kind, label = rng.choice(KINDS), f"К-{labels.pop():02d}"
            _glyph(draw, x, y, kind)
            draw.text((x + 14, y - 8), label, fill=30, font=font)
            truth[label] = {"panel": panel, "kind": kind}
    for p in range(panels):
        own = [60 + step * y for i, y in enumerate(ports) if i * panels // cables == p]
        draw.rectangle((60, own[0] - 5, 130, own[-1] + 5), fill=235, outline=30, width=2)
        draw.text((82, (own[0] + own[-1]) // 2 - 8), f"Щ{p + 1}", fill=0, font=font)
    for _ in range(10 * level):
        _glyph(draw, rng.randint(200, width - 300), rng.randint(40, height - 40), rng.choice(KINDS))
    skew = rng.choice([-1, 1]) * 0.3 * (level - 1)
    image = image.rotate(skew, resample=Image.Resampling.BICUBIC, fillcolor=255)
    image.filter(ImageFilter.GaussianBlur(0.4 + 0.2 * level)).save(work / "plan.png")
    (work / "task.md").write_text(TASK, encoding="utf-8")
    return {"terminals": truth}


def score(answer: Any, truth: Truth) -> float:
    """Доля приборов, у которых верны и щит, и знак."""
    expected: dict[str, dict[str, str]] = truth["terminals"]
    if not isinstance(answer, dict):
        return 0.0
    hits = sum(1 for label, value in expected.items() if answer.get(label) == value)
    return hits / len(expected)
