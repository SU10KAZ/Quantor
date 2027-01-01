"""Пакет роли «оформление» и SSH-вызов Claude CLI из окружения CAD-движка (`python -I`).

Модуль самодостаточен: соседние модули не импортируются (запуск с `-I`). Пакет: манифест,
статистика подписей штриховки `hatch_signatures.json`, страница `source.pdf`, вырезка вида
`plan.png`, увеличенные фрагменты всей страницы `sheet-*.png`, `render.json`, промт и схема.
Фрагменты сохраняют контекст за пределами вида, в том числе легенду, набранную векторными линиями.
"""

import argparse
import hashlib
import importlib
import json
import shlex
import subprocess
import tarfile
from pathlib import Path

# Получатель читает только фиксированный набор имён из архива, который подготовил исполнитель.
# Временная папка и независимый таймаут на сервере ограничивают время хранения пакета.
REMOTE = """
import hashlib, json, os, re, shutil, subprocess, sys, tarfile, tempfile
from pathlib import Path

timeout = int(sys.argv[1])
with tempfile.TemporaryDirectory(prefix="quantor-style-") as directory:
    root = Path(directory)
    names = {"manifest.json", "hatch_signatures.json", "source.pdf", "plan.png",
             "prompt.txt", "schema.json", "render.json", "sheet-top-left.png",
             "sheet-top-right.png", "sheet-bottom-left.png", "sheet-bottom-right.png"}
    with tarfile.open(fileobj=sys.stdin.buffer, mode="r|") as archive:
        for member in archive:
            if member.name not in names or not member.isfile() or member.size > 32 * 1024 * 1024:
                sys.exit("Invalid style package")
            names.remove(member.name)
            with (root / member.name).open("xb") as target:
                shutil.copyfileobj(archive.extractfile(member), target)
    if names:
        sys.exit("Incomplete style package")
    manifest = json.loads((root / "manifest.json").read_bytes())
    model = manifest["model"]
    if not re.fullmatch(r"[a-z0-9][a-z0-9.-]{0,63}", model):
        sys.exit("Invalid model name")
    raw_sources = manifest["sources"]
    if not 1 <= len(raw_sources) <= 8:
        sys.exit("One to eight source documents are required")
    (root / "sources").mkdir()
    sources = {}
    for role, name in raw_sources.items():
        if not re.fullmatch(r"[a-z_]{2,32}", role):
            sys.exit("Invalid source role")
        with Path(name).open("rb") as source:
            data = source.read(16 * 1024 * 1024 + 1)
        if not data.strip() or len(data) > 16 * 1024 * 1024:
            sys.exit("Empty or oversized source: " + role)
        (root / "sources" / (role + ".md")).write_bytes(data)
        sources[role] = {"filename": Path(name).name, "sha256": hashlib.sha256(data).hexdigest()}
    manifest["sources"] = sources
    (root / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
    env = os.environ.copy()
    env["CLAUDE_CODE_DISABLE_ADVISOR_TOOL"] = "1"
    home = Path.home()
    env["PATH"] = os.pathsep.join([str(home / ".local/bin"), env["PATH"]])
    schema = (root / "schema.json").read_text(encoding="utf-8")
    sheet_guidance = json.loads((root / "render.json").read_bytes())["sheet_guidance"]
    try:
        with (root / "prompt.txt").open("rb") as prompt, (root / "answer.json").open("wb") as out:
            subprocess.run(
                [shutil.which("claude", path=env["PATH"]) or "claude",
                 "-p", "--model", model, "--setting-sources", "", "--strict-mcp-config",
                 "--disable-slash-commands", "--no-session-persistence",
                 "--output-format", "json", "--json-schema", schema,
                 "--append-system-prompt", sheet_guidance,
                 "--allowed-tools", "Read", "--permission-mode", "dontAsk"],
                cwd=root, env=env, stdin=prompt, stdout=out,
                stderr=subprocess.DEVNULL, check=True, timeout=timeout,
            )
    except subprocess.TimeoutExpired:
        sys.exit(124)
    with (root / "answer.json").open("rb") as answer:
        data = json.loads(answer.read(4 * 1024 * 1024))
    if isinstance(data, list):
        data = next((item for item in reversed(data) if item.get("type") == "result"), {})
    if data.get("is_error") or not isinstance(data.get("structured_output"), dict):
        sys.exit(3)
    usage = data.get("usage") or {}
    print(json.dumps({
        "sources": sources,
        "report": data["structured_output"],
        "usage": {
            "cost_usd": data.get("total_cost_usd"),
            "duration_ms": data.get("duration_ms"),
            "input_tokens": usage.get("input_tokens"),
            "output_tokens": usage.get("output_tokens"),
        },
        "model": model,
    }, ensure_ascii=False))
"""

SHEET_TILES = (
    ("sheet-top-left.png", (0.0, 0.0, 0.55, 0.55)),
    ("sheet-top-right.png", (0.45, 0.0, 1.0, 0.55)),
    ("sheet-bottom-left.png", (0.0, 0.45, 0.55, 1.0)),
    ("sheet-bottom-right.png", (0.45, 0.45, 1.0, 1.0)),
)
SHEET_GUIDANCE = (
    "Файлы sheet-top-left.png, sheet-top-right.png, sheet-bottom-left.png и "
    "sheet-bottom-right.png показывают весь лист по частям. Ищи условные обозначения в этих "
    "фрагментах, даже если в пакете нет legend.png или на plan.png видна только часть листа. "
    "Сопоставляй образцы из легенды с подписями движка по рисунку штриха и местам на плане. "
    "Границы фрагментов в пунктах повёрнутой страницы указаны в render.json."
)
PACKAGE_FILES = (
    "manifest.json",
    "hatch_signatures.json",
    "source.pdf",
    "plan.png",
    "prompt.txt",
    "schema.json",
    "render.json",
    *(name for name, _ in SHEET_TILES),
)
MAX_MEMBER_BYTES = 32 * 1024 * 1024


def remote_command(timeout: int) -> str:
    return "python3 -c " + shlex.quote(REMOTE) + f" {timeout}"


def render(root: Path) -> None:
    pymupdf = importlib.import_module("pymupdf")  # Окружение CAD-движка, не API.

    manifest = json.loads((root / "manifest.json").read_bytes())
    with pymupdf.open(root / "input.pdf") as source, pymupdf.open() as excerpt:
        index = manifest["pdf_page"] - 1
        excerpt.insert_pdf(source, from_page=index, to_page=index)
        excerpt.save(root / "source.pdf", garbage=4, deflate=True)
        page = excerpt[0]
        clip = page.rect
        if manifest.get("view_zone"):
            clip &= pymupdf.Rect(manifest["view_zone"])
        if clip.is_empty:
            raise ValueError("Вид не пересекает страницу")
        zoom = 2000 / max(clip.width, clip.height)
        pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), clip=clip)
        pix.save(root / "plan.png")
        sheet = page.rect
        legend_headings = [
            heading * page.rotation_matrix for heading in page.search_for("Условные обозначения")
        ]
        tiles = {}
        legend_tiles = []
        for name, (left, top, right, bottom) in SHEET_TILES:
            tile = pymupdf.Rect(
                sheet.x0 + left * sheet.width,
                sheet.y0 + top * sheet.height,
                sheet.x0 + right * sheet.width,
                sheet.y0 + bottom * sheet.height,
            )
            tile_zoom = 2000 / max(tile.width, tile.height)
            detail = page.get_pixmap(matrix=pymupdf.Matrix(tile_zoom, tile_zoom), clip=tile)
            detail.save(root / name)
            if any(tile.contains(heading) for heading in legend_headings):
                legend_tiles.append(name)
            tiles[name] = [
                detail.x / tile_zoom,
                detail.y / tile_zoom,
                (detail.x + detail.width) / tile_zoom,
                (detail.y + detail.height) / tile_zoom,
            ]
    extent = [
        pix.x / zoom,
        pix.y / zoom,
        (pix.x + pix.width) / zoom,
        (pix.y + pix.height) / zoom,
    ]
    guidance = SHEET_GUIDANCE
    if legend_tiles:
        guidance += " Заголовок «Условные обозначения» найден в: " + ", ".join(legend_tiles) + "."
    render_info = {
        "clip": extent,
        "zoom": zoom,
        "sheet_tiles": tiles,
        "legend_tiles": legend_tiles,
        "sheet_guidance": guidance,
    }
    (root / "render.json").write_text(json.dumps(render_info, ensure_ascii=False), encoding="utf-8")


def classify(root: Path, ssh_config: str, timeout: int) -> None:
    render(root)
    # Промт положил исполнитель из активной версии (ai_prompt_versions); здесь он только читается.
    prompt = (root / "prompt.txt").read_bytes().decode("utf-8")
    package = root / "bundle.tar"
    with tarfile.open(package, "w") as archive:
        for name in PACKAGE_FILES:
            path = root / name
            if path.stat().st_size > MAX_MEMBER_BYTES:
                raise ValueError(f"Файл пакета превышает 32 МиБ: {name}")
            archive.add(path, arcname=name)
    command = [
        "ssh",
        "-F",
        ssh_config,
        "-o",
        "BatchMode=yes",
        "-o",
        "StrictHostKeyChecking=yes",
        "-o",
        "ConnectTimeout=10",
        "kg_claude",
        remote_command(timeout),
    ]
    answer = root / "answer.out"
    with package.open("rb") as payload, answer.open("wb") as report:
        result = subprocess.run(command, stdin=payload, stdout=report, check=False)  # noqa: S603
    if result.returncode:
        raise SystemExit(result.returncode)
    data = json.loads(answer.read_bytes())
    data["prompt_sha256"] = hashlib.sha256(prompt.encode()).hexdigest()
    data["bundle_sha256"] = hashlib.sha256(package.read_bytes()).hexdigest()
    (root / "style.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("root", type=Path)
    parser.add_argument("ssh_config")
    parser.add_argument("timeout", type=int)
    args = parser.parse_args()
    classify(args.root, args.ssh_config, args.timeout)
