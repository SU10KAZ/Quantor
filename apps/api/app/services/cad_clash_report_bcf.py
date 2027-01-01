"""Коллизии АР и КР в BCF 2.1 (ADR-0080).

В архив попадают только подтверждённые коллизии. Снимков нет, поэтому нет и файлов снимков.
Неизвестный `IfcGuid` не заполняется. Одинаковый отчёт даёт архив, одинаковый до байта.
"""

from __future__ import annotations

import math
import re
import xml.etree.ElementTree as ET
from collections import Counter
from datetime import UTC, datetime
from io import BytesIO
from typing import Final
from uuid import NAMESPACE_OID, UUID, uuid5
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

from app.contracts.cad_clashes import (
    ClashDecisionState,
    ClashItemRead,
    ClashReportRead,
    ClashStatus,
)
from app.services.cad_clash_report_html import (
    SEVERITY_LABELS,
    TYPE_LABELS,
    as_utc,
    box_size,
    elevation_text,
    measured_text,
    number,
)

BCF_VERSION: Final = "2.1"
NO_GUID_LABEL: Final = "no-ifc-globalid"
VIEWPOINT_FILE: Final = "viewpoint.bcfv"

# Менять нельзя: от пространства имён зависят идентификаторы уже выданных тем.
_NAMESPACE: Final = uuid5(NAMESPACE_OID, "quantor.cad-clash.bcf.v1")
_IFC_GUID: Final = re.compile(r"[0-3][0-9A-Za-z_$]{21}")
_XML_ILLEGAL: Final = re.compile(r"[^\t\n\r\x20-\uD7FF\uE000-\uFFFD\U00010000-\U0010FFFF]")
_ZIP_TIME: Final = (1980, 1, 1, 0, 0, 0)
# Схема BCF требует дату темы. Текущее время сделало бы повторную выгрузку другой.
_NO_DATE: Final = datetime(1980, 1, 1, tzinfo=UTC)

_CAMERA_HEIGHT_M: Final = 5.0
_MIN_VIEW_M: Final = 5.0
_FLOOR_VIEW_M: Final = 60.0

_STATUS: Final[dict[ClashDecisionState, str]] = {
    ClashDecisionState.DRAFT: "Open",
    ClashDecisionState.PROMOTED: "Open",
    ClashDecisionState.DISMISSED: "Closed",
}


def _add(parent: ET.Element, tag: str, text: str) -> None:
    # Управляющие символы из текста PDF в XML недопустимы даже в экранированном виде.
    ET.SubElement(parent, tag).text = _XML_ILLEGAL.sub("\ufffd", text)


def _xml(root: ET.Element) -> bytes:
    ET.indent(root)
    return bytes(ET.tostring(root, encoding="utf-8", xml_declaration=True))


def _guids(clash: ClashItemRead) -> list[str]:
    found = (clash.global_id_ar, clash.global_id_kr)
    return list(dict.fromkeys(g for g in found if g is not None and _IFC_GUID.fullmatch(g)))


def _finite(*values: float | None) -> bool:
    return all(value is not None and math.isfinite(value) for value in values)


def _topics(report: ClashReportRead) -> list[tuple[UUID, ClashItemRead]]:
    """Темы по порядку номеров. Повтор отпечатка не должен затереть чужую папку в архиве."""
    confirmed = [c for c in report.clashes if c.status == ClashStatus.CONFIRMED]
    seen = Counter[str]()
    topics = []
    for clash in sorted(confirmed, key=lambda c: (len(c.clash_id), c.clash_id)):
        name = clash.clash_fingerprint
        repeat = seen[name]
        seen[name] += 1
        topics.append((uuid5(_NAMESPACE, f"{name}:{repeat}" if repeat else name), clash))
    return topics


def _description(report: ClashReportRead, clash: ClashItemRead, project_label: str) -> str:
    lines = [
        clash.description,
        f"Рекомендация: {clash.recommendation}",
        f"Проект: {project_label}",
        f"Этаж: {clash.floor_label}, отметка: {elevation_text(clash.elevation_mm)}",
    ]
    if clash.axes_label:
        lines.append(f"Оси: {clash.axes_label}")
    if (measured := measured_text(clash)) is not None:
        lines.append(f"Измерено: {measured}")
    if clash.area_m2 is not None:
        lines.append(f"Площадь: {number(clash.area_m2)} м²")
    if clash.bbox_mm is None:
        lines.append("Габарит на плане не определён, камера стоит условно.")
    if report.computed_at is None:
        lines.append("Время расчёта неизвестно, дата темы условная.")
    if report.stale:
        lines.append("Отчёт устарел: исходные данные изменились после расчёта.")
    if report.holds or report.skipped_checks:
        lines.append(
            "Отчёт не является полной проверкой объекта. "
            f"Не сверено (HOLD): {len(report.holds)}, "
            f"пропущено проверок (SKIPPED_NO_INPUT): {len(report.skipped_checks)}."
        )
    lines.append("submission_ready=false. Автоматическая проверка не заменяет подпись инженера.")
    return "\n".join(lines)


def _markup(
    report: ClashReportRead, clash: ClashItemRead, topic_id: UUID, project_label: str
) -> bytes:
    """Порядок элементов внутри Topic задан схемой markup.xsd."""
    root = ET.Element("Markup")
    topic = ET.SubElement(
        root,
        "Topic",
        Guid=str(topic_id),
        TopicType="Clash",
        TopicStatus=_STATUS[clash.decision_state],
    )
    _add(topic, "ReferenceLink", f"cad-clash:{clash.clash_fingerprint}")
    for side, ref in (("AR", clash.ar_sheet_ref), ("KR", clash.kr_sheet_ref)):
        if ref:
            _add(topic, "ReferenceLink", f"{side}:{ref}")
    label = TYPE_LABELS[clash.clash_type]
    _add(topic, "Title", f"[{clash.clash_id}] {label}, {clash.floor_label}")
    _add(topic, "Priority", SEVERITY_LABELS[clash.severity])
    _add(topic, "Labels", clash.clash_type.value)
    _add(topic, "Labels", clash.severity.value)
    if not _guids(clash):
        _add(topic, "Labels", NO_GUID_LABEL)
    created = as_utc(report.computed_at or _NO_DATE)
    _add(topic, "CreationDate", created.strftime("%Y-%m-%dT%H:%M:%SZ"))
    _add(topic, "CreationAuthor", "Quantor")
    _add(topic, "Description", _description(report, clash, project_label))
    view = ET.SubElement(root, "Viewpoints", Guid=str(_viewpoint_id(topic_id)))
    _add(view, "Viewpoint", VIEWPOINT_FILE)
    return _xml(root)


def _viewpoint_id(topic_id: UUID) -> UUID:
    return uuid5(topic_id, "viewpoint")


def _vector(parent: ET.Element, tag: str, x: float, y: float, z: float) -> None:
    node = ET.SubElement(parent, tag)
    for axis, value in (("X", x), ("Y", y), ("Z", z)):
        _add(node, axis, f"{value:.6f}")


def _viewpoint(clash: ClashItemRead, topic_id: UUID) -> bytes:
    root = ET.Element("VisualizationInfo", Guid=str(_viewpoint_id(topic_id)))
    if guids := _guids(clash):
        components = ET.SubElement(root, "Components")
        selection = ET.SubElement(components, "Selection")
        for guid in guids:
            ET.SubElement(selection, "Component", IfcGuid=guid)
        # Без явного признака программа вправе скрыть всё, кроме выделенного.
        ET.SubElement(components, "Visibility", DefaultVisibility="true")
    if _finite(clash.cx_mm, clash.cy_mm):
        camera = ET.SubElement(root, "OrthogonalCamera")
        z = (clash.elevation_mm or 0) / 1000 + _CAMERA_HEIGHT_M
        _vector(camera, "CameraViewPoint", clash.cx_mm / 1000, clash.cy_mm / 1000, z)
        _vector(camera, "CameraDirection", 0, 0, -1)
        _vector(camera, "CameraUpVector", 0, 1, 0)
        size = box_size(clash.bbox_mm)
        view = max(max(size) * 1.5 / 1000, _MIN_VIEW_M) if size else _FLOOR_VIEW_M
        _add(camera, "ViewToWorldScale", f"{view:.6f}")
    return _xml(root)


def _version() -> bytes:
    root = ET.Element("Version", VersionId=BCF_VERSION)
    _add(root, "DetailedVersion", BCF_VERSION)
    return _xml(root)


def _write(archive: ZipFile, name: str, data: bytes) -> None:
    info = ZipInfo(name, date_time=_ZIP_TIME)
    info.compress_type = ZIP_DEFLATED
    # По умолчанию зависит от операционной системы.
    info.create_system = 3
    info.external_attr = 0o644 << 16
    archive.writestr(info, data)


def build_clash_report_bcfzip(report: ClashReportRead, *, project_label: str = "Проект") -> bytes:
    """Собрать `.bcfzip`. `project_label` — обезличенная подпись, её задаёт вызывающий."""
    buffer = BytesIO()
    with ZipFile(buffer, "w") as archive:
        _write(archive, "bcf.version", _version())
        for topic_id, clash in _topics(report):
            markup = _markup(report, clash, topic_id, project_label)
            _write(archive, f"{topic_id}/markup.bcf", markup)
            _write(archive, f"{topic_id}/{VIEWPOINT_FILE}", _viewpoint(clash, topic_id))
    return buffer.getvalue()
