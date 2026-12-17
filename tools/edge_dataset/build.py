"""Автономная сборка карточек КР. Запуск только в образе CAD без сети."""

import argparse
import hashlib
import json
import math
import random
from collections import defaultdict
from pathlib import Path
from typing import TypedDict

import pymupdf
from PIL import Image, ImageDraw

SCHEMA = "kr_edge_review_v1"
PROMPT = (
    "Первое изображение — чертёж, второе — его проекция с красной рамкой E1. "
    "Определи графику внутри рамки: structure (конструкция), annotation (ось, размер, "
    "подпись), other_graphics (прочая графика), mixed (совмещение), unclear (неясно). "
    'Ответь только JSON: {"schema":"kr_edge_review_v1","id":"E1","class":"..."}'
)
COLORS = {
    "vertical": "#008662",
    "slab": "#126abc",
    "patch": "#008375",
    "held": "#bc6400",
    "outside": "#a53275",
}


class Issue(TypedDict):
    id: str
    page: int
    view: str
    code: str
    priority: str
    bounds_pt: list[float]


class Layer(TypedDict):
    kind: str
    parts: list[list[list[tuple[float, float]]]]


class Case(TypedDict):
    pdf: str
    masks: str
    original: str
    issues: list[Issue]
    pages: dict[str, dict[str, list[float]]]
    layers: dict[str, list[Layer]]


def digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def encode(value: object) -> str:
    return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def sample(case: Case) -> list[Issue]:
    groups: dict[str, list[Issue]] = defaultdict(list)
    for issue in case["issues"]:
        if issue["code"] == "pdf_edge_only" and issue["priority"] == "review":
            groups[issue["view"]].append(issue)

    def key(item: Issue) -> bytes:
        return hashlib.sha256(("edge-pilot-v1:" + item["id"]).encode()).digest()

    ranked = [
        (i, key(item), item)
        for group in groups.values()
        for i, item in enumerate(sorted(group, key=key))
    ]
    return [item for _, _, item in sorted(ranked, key=lambda row: row[:2])[:80]]


def save_pair(
    folder: Path, uid: str, clean: Image.Image, overlay: Image.Image, box: list[int]
) -> dict[str, object]:
    x, y, a, b = box
    if not (0 <= x < a < clean.width and 0 <= y < b < clean.height):
        raise ValueError("invalid_marker")
    pen = ImageDraw.Draw(overlay)
    pen.rectangle((x, y, a, b), outline="#d90f41", width=3)
    tag_x, tag_y = min(x, clean.width - 29), max(0, y - 20)
    pen.rectangle((tag_x, tag_y, tag_x + 28, tag_y + 18), fill="#d90f41")
    pen.text((tag_x + 4, tag_y + 1), "E1", fill="white", font_size=14)
    row: dict[str, object] = {"id": uid, "marker_px": box, "size_px": clean.size}
    for name, image in (("source", clean), ("overlay", overlay)):
        file = f"images/{uid}-{name}.png"
        image.save(folder / file)
        row[name] = file
        row[name + "_sha256"] = digest(folder / file)
    return row


def render(
    folder: Path,
    uid: str,
    display: pymupdf.DisplayList,
    issue: Issue,
    layers: list[Layer],
) -> dict[str, object]:
    bounds = pymupdf.Rect(issue["bounds_pt"])
    if bounds.is_empty or bounds.is_infinite or not display.rect.contains(bounds):
        raise ValueError("outside_page")
    padding = max(72, 0.35 * max(bounds.width, bounds.height))
    clip = (bounds + (-padding, -padding, padding, padding)) & display.rect
    rate = min(4.0, 1022 / max(clip.width, clip.height))
    pix = display.get_pixmap(
        matrix=pymupdf.Matrix(rate, rate),
        clip=clip,
        colorspace=pymupdf.csGRAY,
        alpha=False,
    )
    clean = Image.frombytes("L", (pix.width, pix.height), pix.samples)
    overlay = clean.convert("RGB")
    draw = ImageDraw.Draw(overlay)

    def point(x: float, y: float) -> tuple[float, float]:
        return x * rate - pix.x, y * rate - pix.y

    for layer in layers:
        for part in layer["parts"]:
            for ring in part:
                path = [point(x, y) for x, y in ring]
                if path:
                    draw.line([*path, path[0]], fill=COLORS[layer["kind"]], width=2)
    x, y = point(bounds.x0, bounds.y0)
    a, b = point(bounds.x1, bounds.y1)
    marker = [
        max(0, math.floor(x) - 5),
        max(0, math.floor(y) - 5),
        min(clean.width - 1, math.ceil(a) + 5),
        min(clean.height - 1, math.ceil(b) + 5),
    ]
    row = save_pair(folder, uid, clean, overlay, marker)
    row.update(
        issue_id=issue["id"],
        page=issue["page"],
        view=issue["view"],
        bounds_pt=issue["bounds_pt"],
        clip_pt=list(clip),
        px_per_pt=rate,
        origin_px=[pix.x, pix.y],
    )
    return row


def real_pack(
    folder: Path, source: Path, case: Case, records: list[Issue], sha: str
) -> None:
    pdf = (source / case["original"]).resolve()
    if not pdf.is_relative_to(source.resolve()) or digest(pdf) != case["pdf"]:
        raise ValueError("source_hash_or_path")
    (folder / "images").mkdir(parents=True)
    indexed = list(enumerate(records, 1))
    rows: dict[int, dict[str, object]] = {}
    with pymupdf.open(pdf) as doc:
        for number in sorted({i["page"] for i in records}):
            if not 1 <= number <= len(doc):
                raise ValueError("invalid_page")
            page = doc[number - 1]
            display = page.get_displaylist(annots=False)
            size = case["pages"][str(number)]["size_pt"]
            if (
                max(
                    abs(display.rect.width - size[0]),
                    abs(display.rect.height - size[1]),
                )
                > 0.01
            ):
                raise ValueError("page_size_mismatch")
            for pos, item in indexed:
                if item["page"] == number:
                    rows[pos] = render(
                        folder,
                        f"e{pos:03}",
                        display,
                        item,
                        case["layers"][item["view"]],
                    )
                    rows[pos]["rotation"] = page.rotation
    cards = [rows[i] for i, _ in indexed]
    index = folder / "cards.jsonl"
    index.write_text("".join(encode(c) + "\n" for c in cards), encoding="utf-8")
    fingerprint = digest(index)
    manifest = {
        "schema": SCHEMA,
        "source": "private_review",
        "role": "unlabelled",
        "sampling": "edge-pilot-v1",
        "pdf_sha256": case["pdf"],
        "masks_sha256": case["masks"],
        "register_sha256": sha,
        "cards_sha256": fingerprint,
        "count": len(cards),
        "script_sha256": digest(Path(__file__)),
        "pymupdf": pymupdf.VersionBind,
        "prompt": PROMPT,
    }
    (folder / "manifest.json").write_text(encode(manifest), encoding="utf-8")
    payload = {"key": fingerprint, "pages": [issue["page"] for issue in records]}
    html = Path(__file__).with_name("review.html").read_text(encoding="utf-8")
    (folder / "index.html").write_text(
        html.replace("__PACK__", encode(payload)), encoding="utf-8"
    )


def synthetic(folder: Path) -> None:
    """Парные контрпримеры: замена содержимого рамки при неизменном окружении."""
    (folder / "images").mkdir(parents=True)
    rows: list[str] = []
    rng = random.Random(42)
    for group in range(32):
        base = Image.new("L", (640, 640), 255)
        pen = ImageDraw.Draw(base)
        top, bottom = rng.randint(55, 142), rng.randint(498, 585)
        pen.rectangle((48, top, 592, bottom), fill=244, outline=50, width=2)
        for x in (100, 495):
            pen.rectangle((x, top, x + 36, top + 50), fill=130, outline=35)
        left, right = rng.randint(84, 215), rng.randint(425, 556)
        y = rng.randint(285, 365)
        thickness = rng.randint(22, 46)
        text = str(rng.choice((1200, 1800, 2400, 3600, 6000)))
        for label in ("structure", "annotation", "mixed"):
            image = base.copy()
            pen = ImageDraw.Draw(image)
            if label != "annotation":
                pen.rectangle(
                    (left, y, right, y + thickness), fill=168, outline=10, width=2
                )
                for x in range(left + 2, right - thickness, 14):
                    pen.line((x, y + thickness, x + thickness, y), fill=65)
            if label != "structure":
                h = y - 27
                pen.line((left - 15, h, right + 15, h), fill=35, width=2)
                for x in (left, right):
                    pen.line((x, h - 14, x, y + 10), fill=35)
                    pen.line((x - 6, h + 6, x + 6, h - 6), fill=25, width=3)
                pen.text(
                    ((left + right) // 2, h - 3),
                    text,
                    anchor="mb",
                    fill=20,
                    font_size=21,
                )
            overlay = image.convert("RGB")
            pen = ImageDraw.Draw(overlay)
            pen.rectangle((48, top, 592, bottom), outline=COLORS["slab"], width=2)
            for x in (100, 495):
                pen.rectangle(
                    (x, top, x + 36, top + 50), outline=COLORS["vertical"], width=2
                )
            marker = [left - 24, y - 66, right + 24, y + 60]
            if group % 2:
                image = image.transpose(Image.Transpose.ROTATE_90)
                overlay = overlay.transpose(Image.Transpose.ROTATE_90)
                marker = [marker[1], 639 - marker[2], marker[3], 639 - marker[0]]
            uid = digest_id(group, label)
            pair = save_pair(folder, uid, image, overlay, marker)
            pair["group"] = group
            pair["images"] = [pair["source"], pair["overlay"]]
            pair["messages"] = [
                {
                    "role": "user",
                    "content": [
                        {"type": "image"},
                        {"type": "image"},
                        {"type": "text", "text": PROMPT},
                    ],
                },
                {
                    "role": "assistant",
                    "content": [
                        {
                            "type": "text",
                            "text": encode(
                                {"schema": SCHEMA, "id": "E1", "class": label}
                            ),
                        },
                    ],
                },
            ]
            rows.append(encode(pair))
    rng.shuffle(rows)
    train = folder / "train.jsonl"
    train.write_text("\n".join(rows) + "\n", encoding="utf-8")
    (folder / "manifest.json").write_text(
        encode(
            {
                "schema": SCHEMA,
                "source": "synthetic",
                "role": "train_smoke_only",
                "count": len(rows),
                "groups": 32,
                "train_sha256": digest(train),
                "script_sha256": digest(Path(__file__)),
            }
        ),
        encoding="utf-8",
    )


def digest_id(group: int, label: str) -> str:
    return hashlib.sha256(f"demo-v1:{group}:{label}".encode()).hexdigest()[:16]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument(
        "--source", type=Path, help="Каталог сверки. Без него — только синтетика."
    )
    args = parser.parse_args()
    out: Path = args.out.resolve()
    if any((p / ".git").exists() for p in (out, *out.parents)):
        raise ValueError("output_inside_repository")
    out.mkdir()
    if args.source is None:
        synthetic(out)
        return
    register = args.source / "register.json"
    data = json.loads(register.read_bytes())
    if (
        data["version"] not in ("site.audit.v1", "site.audit.rechecked.v1")
        or data["accepted"] is not False
    ):
        raise ValueError("unexpected_source")
    sha = digest(register)
    cases: dict[str, Case] = data["cases"]
    links: list[str] = []
    for case in cases.values():
        records = sample(case)
        if not records:
            continue
        name = f"volume-{len(links) + 1:02}"
        real_pack(out / name, args.source, case, records, sha)
        links.append(
            f'<p><a href="{name}/index.html">Том {len(links) + 1} · {len(records)} карточек</a></p>'
        )
        print(name, len(records), flush=True)
    if not links:
        raise ValueError("no_candidates")
    (out / "index.html").write_text(
        '<!doctype html><html lang="ru"><meta charset="utf-8"><title>Quantor · Разметка КР</title>'
        "<style>body{margin:8vh auto;max-width:660px;font:18px/1.6 system-ui;color:#17364a}"
        "a{color:#006959}p{border-bottom:1px solid #d5e0e5;padding:6px 0}</style>"
        "<h1>Quantor · Разметка КР</h1>Начните с первых восьми карточек каждого тома. "
        "Выгружайте решения отдельно по каждому тому. Прогресс хранится в текущем браузере."
        + "".join(links)
        + "</html>",
        encoding="utf-8",
    )


if __name__ == "__main__":
    main()
