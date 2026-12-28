"""Доказательства для пробной сборки в пределах одной версии группы КР."""

import argparse
import json
from pathlib import Path

from kr_review_files import read_group
from kr_support_trial import trial


def options(path):
    report, rows, shapes = read_group(path)
    if (
        report["accepted"] is not False
        or report["engineer_accepted"] is not False
        or "support_trials" in report
    ):
        raise ValueError("base_draft_required")
    lookup = {r["gid"]: r for r in rows}
    checks = {}
    for c in report["recovery"]["height_checks"]:
        if c["delta_mm"] in (None, 0):
            continue
        gid = c["gid"]
        r = lookup[gid]
        target = r["z1"] + c["delta_mm"]
        if (
            gid in checks
            or c["height_mm"] != r["z1"] - r["z0"]
            or c["to_slab_mm"] != target - r["z0"]
        ):
            raise ValueError("invalid_height_check")
        checks[gid] = {
            **trial(rows, shapes, gid, target),
            "from_mm": r["z1"],
            "to_mm": target,
        }
    return {
        "accepted": False,
        "group": report["group"],
        "masks_sha256": report["masks_sha256"],
        "source_sha256": report["source_sha256"],
        "revision_id": report["revision_id"],
        "checks": checks,
    }


def selection(doc, group, revision_id, masks_sha256, source_sha256):
    if (
        doc.get("accepted") is not False
        or doc.get("group") != group
        or doc.get("revision_id") != str(revision_id)
        or doc.get("masks_sha256") != masks_sha256
        or doc.get("source_sha256") != source_sha256
    ):
        raise ValueError("different_revision")
    targets = {}
    for gid, c in doc["checks"].items():
        if c["ok"] is True:
            if c["accepted"] is not False or type(c["to_mm"]) is not int:
                raise ValueError("bad_proposal")
            targets[gid] = c["to_mm"]
    if not targets:
        raise ValueError("no_candidates")
    return targets


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("ifc", type=Path)
    cli.add_argument("output", type=Path)
    args = cli.parse_args()
    data = options(args.ifc)
    with args.output.open("x", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, allow_nan=False)
