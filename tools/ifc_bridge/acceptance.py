"""Отчёты `tools/cad_engine` -> аргументы `kr_acceptance.review`.

Модуль только согласует форматы: решение о воспроизводимости принимает `review`,
приёмку - человек.
"""

import re
from typing import Final

from tools.ifc_bridge.contracts import InventorySnapshot, ReviewArgs, WorkerReport

_REPORT_SCHEMA: Final = "quantor.kr.review.v1"
_REQUIRED: Final = (
    "source_sha256",
    "revision_id",
    "source_views",
    "group",
    "elements",
    "ledger_sha256",
    "ifc_sha256",
)
_SHA256_RE: Final = re.compile(r"[0-9a-f]{64}")


def _text(raw: dict[str, object], key: str) -> str:
    value = raw[key]
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"invalid_inventory:{key}")
    return value


def _sha256(raw: dict[str, object], key: str) -> str:
    value = _text(raw, key)
    if _SHA256_RE.fullmatch(value) is None:
        raise ValueError(f"invalid_inventory:{key}")
    return value


def _count(value: object, key: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError(f"invalid_inventory:{key}")
    return value


def _items(raw: dict[str, object], key: str) -> tuple[object, ...]:
    value = raw.get(key, ())
    if not isinstance(value, list | tuple):
        raise TypeError(f"invalid_inventory:{key}")
    return tuple(value)


def _source_views(raw: dict[str, object]) -> tuple[str, ...]:
    """Ключи видов: `kr_model_report` пишет словарь «вид -> описание»."""
    value = raw["source_views"]
    if not isinstance(value, dict | list | tuple):
        raise TypeError("invalid_inventory:source_views")
    views = tuple(value)
    if (
        not views
        or not all(isinstance(view, str) and view for view in views)
        or len(set(views)) != len(views)
    ):
        raise ValueError("invalid_inventory:source_views")
    return tuple(sorted(views))


def _face_counts(raw: dict[str, object]) -> dict[str, int]:
    value = raw.get("face_counts", {})
    if not isinstance(value, dict) or not all(isinstance(code, str) for code in value):
        raise ValueError("invalid_inventory:face_counts")
    return {code: _count(number, "face_counts") for code, number in value.items()}


def from_cad_engine_inventory(raw: object, *, section_key: str) -> InventorySnapshot:
    """Прочитать отчёт группы; неизвестный или неполный формат отклоняется."""
    if not isinstance(raw, dict) or not all(isinstance(key, str) for key in raw):
        raise ValueError("invalid_inventory:format")
    if raw.get("schema", _REPORT_SCHEMA) != _REPORT_SCHEMA:
        raise ValueError("invalid_inventory:schema")
    missing = [key for key in _REQUIRED if key not in raw]
    if missing:
        raise ValueError(f"invalid_inventory:missing:{','.join(missing)}")
    return InventorySnapshot(
        section_key=section_key,
        source_sha256=_sha256(raw, "source_sha256"),
        revision_id=_text(raw, "revision_id"),
        source_views=_source_views(raw),
        group=_text(raw, "group"),
        elements=_count(raw["elements"], "elements"),
        ledger_sha256=_sha256(raw, "ledger_sha256"),
        ifc_sha256=_sha256(raw, "ifc_sha256"),
        clashes=_items(raw, "clashes"),
        face_counts=_face_counts(raw),
        faces=_items(raw, "faces"),
        raw=dict(raw),
    )


def _review_item(snapshot: InventorySnapshot) -> dict[str, object]:
    return {
        "source_sha256": snapshot.source_sha256,
        "revision_id": snapshot.revision_id,
        "source_views": list(snapshot.source_views),
        "group": snapshot.group,
        "elements": snapshot.elements,
        "ledger_sha256": snapshot.ledger_sha256,
        "ifc_sha256": snapshot.ifc_sha256,
        "clashes": list(snapshot.clashes),
        "face_counts": dict(snapshot.face_counts),
        "faces": list(snapshot.faces),
    }


def _verified(rebuilt: InventorySnapshot, report: WorkerReport) -> dict[str, object]:
    """Запись проверки группы; `review` принимает её только с пустыми списками.

    `read` - число тел, которые воркер действительно прочитал. Без сверки геометрии
    оно равно нулю, и группа с телами подтверждённой не станет.
    """
    errors = list(report.issues)
    if not report.moscow_content_verified:
        errors.append("moscow_content_not_verified")
    if report.verification_ok is False:
        errors.append("ifc_verification_failed")
    mismatch = [] if report.ifc_sha256 == rebuilt.ifc_sha256 else ["ifc_sha256"]
    return {
        "sha256": report.ifc_sha256,
        "read": report.checked_elements,
        "absent": [],
        "errors": errors,
        "mismatch": mismatch,
    }


def to_kr_acceptance_payload(
    *,
    baseline: InventorySnapshot,
    rebuilt: InventorySnapshot,
    expected_pdf: frozenset[str],
    parsed_pdf: frozenset[str],
    verification: WorkerReport,
) -> ReviewArgs:
    """Собрать аргументы для `kr_acceptance.review(**payload)`."""
    if baseline.section_key != rebuilt.section_key:
        raise ValueError("section_mismatch")
    return {
        "baseline": [_review_item(baseline)],
        "rebuilt": [_review_item(rebuilt)],
        "expected_pdf": sorted(expected_pdf),
        "parsed_pdf": sorted(parsed_pdf),
        "verified": {rebuilt.group: _verified(rebuilt, verification)},
    }
