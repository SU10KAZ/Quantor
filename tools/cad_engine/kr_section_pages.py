"""Поиск листов разрезов для сверки. Совпадение отметок само по себе не связывает сетки."""

import hashlib
import re
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

import pymupdf
from app.contracts.cad_monolith import MonolithSectionFile

_TITLE = re.compile(
    r"^(?:разрезы?|сечения?)\s+[А-ЯA-Z0-9/\.]+\s*[-–—]\s*[А-ЯA-Z0-9/\.]+", re.IGNORECASE
)
_MARK = re.compile(r"([+−-])([0-9]{1,3})[.,]([0-9]{3})")


@dataclass(frozen=True)
class SectionBook:
    source_sha256: str
    pages: tuple[MonolithSectionFile, ...]

    @classmethod
    def read(cls, path: Path, expected: str):
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != expected:
            raise ValueError("Разрезы относятся к другой ревизии PDF")
        found = []
        with pymupdf.open(stream=data, filetype="pdf") as doc:
            for page in doc:
                lines = []
                for b in page.get_text("dict", flags=0)["blocks"]:
                    for line in b.get("lines", []):
                        text = " ".join(
                            "".join(s["text"] for s in line["spans"]).split()
                        )
                        if _MARK.fullmatch(text) or _TITLE.match(text):
                            rect = pymupdf.Rect(line["bbox"]) * page.rotation_matrix
                            lines.append(
                                (
                                    text,
                                    (
                                        rect.x0 / page.rect.width,
                                        rect.y0 / page.rect.height,
                                        rect.x1 / page.rect.width,
                                        rect.y1 / page.rect.height,
                                    ),
                                )
                            )
                if section := parse_page(page.number + 1, lines):
                    found.append(section)
        return cls(expected, tuple(found))

    def candidates(self, levels: set[int], plans: set[int]):
        """Отбираем страницы с тремя и более разными общими отметками, вне самих планов."""
        return [
            s
            for s in self.pages
            if s.page not in plans and len(levels.intersection(s.labels)) >= 3
        ]


def parse_page(page: int, lines: list[tuple[str, tuple[float, float, float, float]]]):
    if not any(_TITLE.match(s) for s, _ in lines):
        return None
    marks = defaultdict(list)
    for s, box in lines:
        match = _MARK.fullmatch(s)
        x, y, r, b = box
        if not match or not (0 <= x < r <= 1 and 0 <= y < b <= 1):
            continue
        sign, m, mm = match.groups()
        z = (1 if sign == "+" else -1) * (int(m) * 1000 + int(mm))
        marks[z].append(box)
    if not 3 <= len(marks) <= 2048:
        return None
    labels = {}
    for z, boxes in marks.items():
        first = min(boxes, key=lambda a: a[2])
        last = max(boxes, key=lambda a: a[0])
        labels[z] = [first, last] if first[2] < last[0] else [first]
    return MonolithSectionFile(page=page, labels=labels)
