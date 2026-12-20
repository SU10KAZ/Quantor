"""Контроль выреза из готового JSON по растровым вставкам PDF."""

import hashlib
import json
from pathlib import Path

import numpy as np
import pymupdf as pdf
import pytest
from shapely import box

from frame_review.verify import verify


@pytest.mark.parametrize("rotation", [0, 90, 180, 270])
@pytest.mark.parametrize("issue", ["ok", "missing_ink", "missing_seam", "material", "moved"])
def test_serialized_hole(tmp_path: Path, rotation: int, issue: str) -> None:
    rgb = np.full((480, 640, 3), 228, np.uint8)
    rgb[197:283, 237:403] = 0
    rgb[200:280, 240:400] = 255
    rgb[200:215, 260] = 0
    if issue == "material":
        rgb[203, 242] = 231
    with pdf.open() as doc:
        page = doc.new_page(width=160, height=120)
        for i, half in enumerate(np.split(rgb, 2, axis=1)):
            pixmap = pdf.Pixmap(pdf.csRGB, 320, 480, half.tobytes(), False)
            page.insert_image(pdf.Rect(80 * i, 0, 80 * (i + 1), 120), pixmap=pixmap)
        page.set_rotation(rotation)
        doc.save(tmp_path / "input.pdf")
    (tmp_path / "input.json").write_bytes(b'{"page":{"page_index":1}}')
    proposal = {
        "schema": "review.hole.v1",
        "original": [list(box(61, 51, 99, 69).exterior.coords)],
        "variant": [list(box(61 if issue == "moved" else 60, 50, 100, 70).exterior.coords)],
        "risks": [risk for risk in ("ink", "seam") if issue != f"missing_{risk}"],
    }
    raw = json.dumps({"entries": [{"proposal": proposal}]}).encode()
    (tmp_path / "review.json").write_bytes(raw)
    receipt = tmp_path / "review.sha256"
    if issue == "ok":
        verify(tmp_path)
        assert receipt.read_bytes() == hashlib.sha256(raw).hexdigest().encode()
    else:
        with pytest.raises(ValueError, match=r"warnings|material|different_strokes"):
            verify(tmp_path)
        assert not receipt.exists()
