"""Запись IFC4 текстом STEP: общий каркас координационного файла и выгрузки модели (ADR-0071).

Без ifcopenshell: в образе API тяжёлых зависимостей нет (ADR-0035). Единицы - мм.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import datetime
from typing import IO, Final

IFC_GUID_CHARS: Final = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz_$"


def ifc_guid(value: uuid.UUID) -> str:
    """GlobalId IFC: 128 бит uuid в 22 знаках (основание 64, первый знак - старшие 2 бита)."""
    number = value.int
    chars = []
    for _ in range(22):
        number, rest = divmod(number, 64)
        chars.append(IFC_GUID_CHARS[rest])
    return "".join(reversed(chars))


def step_text(value: str) -> str:
    """Строка STEP: апостроф и обратная косая удваиваются, не-ASCII - кодом X2 (UTF-16)."""
    out: list[str] = []
    wide: list[str] = []

    def flush() -> None:
        if wide:
            data = "".join(wide).encode("utf-16-be").hex().upper()
            out.append(f"\\X2\\{data}\\X0\\")
            wide.clear()

    for char in value:
        if 32 <= ord(char) < 127:
            flush()
            out.append("''" if char == "'" else "\\\\" if char == "\\" else char)
        else:
            wide.append(char)
    flush()
    return "'" + "".join(out) + "'"


def real(value: float) -> str:
    text = f"{float(value):.3f}".rstrip("0")
    return text if not text.endswith(".") else text + "0"


class StepWriter:
    """Пишет файл IFC4 сразу в `out`: заголовок, записи по порядку номеров, в конце `close`.

    Модель большого здания - сотни МБ текста, поэтому записи в памяти не копятся.
    """

    def __init__(
        self,
        out: IO[bytes],
        *,
        name: str,
        moment: datetime,
        view_definition: str = "CoordinationView",
    ) -> None:
        if view_definition not in ("CoordinationView", "ReferenceView_V1.2"):
            raise ValueError("unsupported_view_definition")
        self.view_definition = view_definition
        self._axis_points: dict[str, tuple[float, float]] = {}
        self._out = out
        self._count = 0
        stamp = moment.strftime("%Y-%m-%dT%H:%M:%S")
        out.write(
            (
                "ISO-10303-21;\nHEADER;\n"
                f"FILE_DESCRIPTION(('ViewDefinition [{view_definition}]'),'2;1');\n"
                f"FILE_NAME({step_text(name)},'{stamp}',(''),(''),'Quantor','Quantor','');\n"
                "FILE_SCHEMA(('IFC4'));\nENDSEC;\nDATA;\n"
            ).encode("ascii")
        )

    def add(self, entity: str) -> str:
        if self.view_definition == "ReferenceView_V1.2" and entity.startswith("IFCPOLYLINE(("):
            # Общий писатель сетки передаёт отрезок по двум ссылкам point2.
            refs = entity.removeprefix("IFCPOLYLINE((").removesuffix("))").split(",")
            points = [self._axis_points.pop(ref) for ref in refs]
            return self.indexed_curve(points, closed=False)
        self._count += 1
        self._out.write(f"#{self._count}={entity};\n".encode("ascii"))
        return f"#{self._count}"

    def point2(self, x: float, y: float) -> str:
        ref = self.add(f"IFCCARTESIANPOINT(({real(x)},{real(y)}))")
        if self.view_definition == "ReferenceView_V1.2":
            self._axis_points[ref] = (x, y)
        return ref

    def indexed_curve(self, points: Sequence[tuple[float, float]], *, closed: bool) -> str:
        coords = ",".join(f"({real(x)},{real(y)})" for x, y in points)
        point_list = self.add(f"IFCCARTESIANPOINTLIST2D(({coords}))")
        indices = ",".join(str(i) for i in range(1, len(points) + 1))
        if closed:
            indices += ",1"
        return self.add(f"IFCINDEXEDPOLYCURVE({point_list},(IFCLINEINDEX(({indices}))),.F.)")

    def placement(self, z: float, relative_to: str | None) -> str:
        origin = self.add(f"IFCCARTESIANPOINT((0.,0.,{real(z)}))")
        axis = self.add(f"IFCAXIS2PLACEMENT3D({origin},$,$)")
        return self.add(f"IFCLOCALPLACEMENT({relative_to or '$'},{axis})")

    def close(self) -> None:
        self._out.write(b"ENDSEC;\nEND-ISO-10303-21;\n")
