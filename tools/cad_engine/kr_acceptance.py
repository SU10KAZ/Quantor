"""Итог воспроизводимости импорта одной и той же выборки, без автоматической приёмки."""

from collections import Counter


def inventory(items):
    result = {}
    for report in items:
        key = (
            report["source_sha256"],
            report["revision_id"],
            tuple(sorted(report["source_views"])),
        )
        if not key[2] or key in result:
            raise ValueError("Пустая или неоднозначная группа видов")
        result[key] = report
    return result


def review(baseline, rebuilt, expected_pdf, parsed_pdf, verified):
    """Имена и порядковые номера групп не доказывают идентичность наборов видов."""
    expected, parsed = set(expected_pdf), set(parsed_pdf)
    if not expected or parsed - expected:
        raise ValueError("Неверная выборка PDF")
    a, b = inventory(baseline), inventory(rebuilt)
    if any(k[0] not in expected for k in a) or any(k[0] not in parsed for k in b):
        raise ValueError("Модель вне входной выборки")
    failures = []
    totals = Counter()
    for key in sorted(a.keys() | b.keys()):
        old, new = a.get(key), b.get(key)
        if not old or not new:
            failures.append(
                {
                    "code": "group_lost" if old else "new_group",
                    "group": (old or new)["group"],
                }
            )
        elif (
            old["elements"] != new["elements"]
            or old["ledger_sha256"] != new["ledger_sha256"]
        ):
            failures.append(
                {
                    "code": "changed_ledger",
                    "before": old["group"],
                    "after": new["group"],
                }
            )
        else:
            totals["same_ledger"] += 1
        if new:
            qa = verified.get(new["group"])
            if (
                not qa
                or qa.get("sha256") != new["ifc_sha256"]
                or qa.get("read") != new["elements"]
                or any(qa.get(k) != [] for k in ("absent", "errors", "mismatch"))
            ):
                failures.append({"code": "verification_failed", "group": new["group"]})
            totals.update(
                elements=new["elements"],
                clashes=len(new["clashes"]),
                gaps=new["face_counts"].get("clearance", 0),
                free_faces=len(new["faces"]),
            )
    missing = sorted(expected - {k[0] for k in b})
    return {
        "accepted": False,
        "engineer_accepted": False,
        "missing_pdf": sorted(expected - parsed),
        "without_bodies": missing,
        "issues": failures,
        "totals": dict(totals),
        "reproduced": not (failures or missing),
    }
