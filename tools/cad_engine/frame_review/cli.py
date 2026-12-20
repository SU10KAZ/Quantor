"""python -I tools/cad_engine/frame_review/cli.py <folder>"""

import hashlib
import json
import sys
from pathlib import Path
from tempfile import NamedTemporaryFile

if __name__ == "__main__":
    sys.dont_write_bytecode = True
    engine = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(engine))
    # В worker окружение очищено. Генераторы закреплены рядом с venv;
    # в локальном checkout они лежат в соседнем репозитории.
    for root in (
        Path(sys.prefix).parent / "generators",
        engine.parents[2] / "CAD_engine/generators",
    ):
        if (root / "cad_monolith/cad_monolith").is_dir():
            sys.path.insert(1, str(root / "cad_monolith"))
            break


def main(folder: Path) -> None:
    import pymupdf

    from frame_review.review import report

    source = folder / "input.pdf"
    payload = folder / "input.json"
    if payload.stat().st_size > 32 * 1024**2:
        raise ValueError("input_budget")
    data = json.loads(payload.read_bytes())
    with source.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != data["pdf"]:
            raise ValueError("pdf_digest")
    with pymupdf.open(source) as doc:
        if not doc.is_pdf or doc.needs_pass or doc.is_repaired:
            raise ValueError("pdf")
        raw = report(doc, data)
    with NamedTemporaryFile(dir=folder, delete_on_close=False) as file:
        file.write(raw)
        file.close()
        Path(file.name).replace(folder / "review.json")


if __name__ == "__main__":
    try:
        if len(sys.argv) != 2 and not (len(sys.argv) == 3 and sys.argv[1] == "--verify"):
            raise ValueError("arguments")
        directory = Path(sys.argv[-1])
        main(directory)
        if len(sys.argv) == 3:
            from frame_review.verify import verify

            verify(directory)
    except (ArithmeticError, KeyError, OSError, RuntimeError, TypeError, ValueError):
        sys.exit("frame_review_failed")
