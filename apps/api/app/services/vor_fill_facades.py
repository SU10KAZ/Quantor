"""Объекты сверки ВОР по ведомости фасадов. Ключ работы не зависит от листа и ревизии."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from math import fsum
from typing import Literal
from uuid import UUID

from app.contracts.vor_fill import (
    ProjectVolumeSplitRead,
    VorElementContribution,
    VorKindUnavailableRead,
    VorObjectRead,
    VorObjectSourceRead,
    VorQuantityRead,
    VorQuantityUnit,
)
from app.services.cad_facade_takeoff import (
    WINDOWS_AND_DOORS,
    FacadeElementQuantity,
    FacadeObjects,
    FacadeTakeoff,
    FacadeViewTakeoff,
    build_takeoff,
)
from app.services.vor_suggest_rules import facade_key

type SubKind = Literal["cladding", "plinth", "opening", "curtain_wall", "band", "balcony"]
type Amounts = dict[VorQuantityUnit, float | None]

_SYSTEMS = {
    "nvf": "НВФ",
    "sftk": "СФТК",
    "brick": "кирпич",
    "stone": "камень",
    "panel": "панели",
    "metal_cassette": "металлокассеты",
    "stucco": "штукатурка",
}
_NAMES = {
    "cladding_zone": "Облицовка фасада",
    "plinth": "Цоколь",
    "blind_area": "Отмостка",
    "belt_course": "Поясок",
    "cornice": "Карниз",
    "parapet": "Облицовка парапета",
    "balcony": "Ограждение балкона",
    "loggia": "Ограждение лоджии",
    "balcony_door": "Балконная дверь",
    "entrance_door": "Входная дверь",
}


@dataclass(frozen=True)
class _Work:
    kind: SubKind
    identity: tuple[str, ...]
    title: str
    values: Amounts


def _works(e: FacadeElementQuantity) -> Iterator[_Work]:
    if e.system_unknown:
        return
    kind = e.element_kind
    material = e.material_label or ""
    label = ", ".join(filter(None, (_SYSTEMS.get(e.system, ""), material)))
    identity: tuple[str, ...] = (kind, e.system, material)
    title = _NAMES.get(kind, "") + (f", {label}" if label else "")
    if kind in ("cladding_zone", "plinth"):
        yield _Work(
            "cladding" if kind == "cladding_zone" else "plinth",
            identity,
            title,
            {"m2": e.s_net_m2},
        )
    elif kind == "curtain_wall":
        panel = {True: "глухая часть", False: "прозрачная часть", None: ""}[e.spandrel]
        title = ", ".join(filter(None, ("Витраж", e.system, panel)))
        identity = (kind, e.system, str(e.spandrel))
        yield _Work("curtain_wall", identity, title, {"m2": e.s_net_m2})
        for code, name, value in (
            ("mullions", "Импосты", e.l_mullions_m),
            ("transoms", "Ригели", e.l_transoms_m),
        ):
            if value is not None:
                yield _Work("curtain_wall", (*identity, code), f"{name}, {title}", {"m": value})
    elif kind in WINDOWS_AND_DOORS:
        if e.window_type_key:
            title = f"Окно {e.window_type_key}"
            identity = (kind, e.window_type_key)
        yield _Work("opening", identity, title, {"pcs": e.pcs, "m2": e.s_net_m2})
        yield _Work(
            "opening", ("reveals",), "Откосы проёмов", {"m": e.l_reveals_m, "m2": e.s_reveals_m2}
        )
        if e.l_drip_m is not None:
            yield _Work("opening", ("drip",), "Оконные отливы", {"m": e.l_drip_m})
    else:
        sub: SubKind = "band"
        if kind in ("balcony", "loggia"):
            sub = "balcony"
        elif kind == "blind_area":
            sub = "plinth"
        yield _Work(sub, identity, title, {"m": e.length_m, "m2": e.s_net_m2})


@dataclass
class _Group:
    title: str
    sources: dict[UUID, VorObjectSourceRead] = field(default_factory=dict)
    parts: list[VorElementContribution] = field(default_factory=list)
    missing: set[VorQuantityUnit] = field(default_factory=set)
    incomplete: bool = False
    hold: bool = False

    def add(self, view: FacadeViewTakeoff, e: FacadeElementQuantity, work: _Work) -> None:
        weak = view.binding_status == "weak"
        self.hold |= weak
        self.incomplete |= bool(set(view.warnings) - {"facade_reveal_depth_missing"})
        self.missing.update(unit for unit, value in work.values.items() if value is None)
        label = f"{view.title} · стр. {view.page_index + 1} · {view.view_key}"
        if view.axes_label:
            label += f" · оси {view.axes_label}"
        self.sources[view.view_id] = VorObjectSourceRead(
            revision_id=view.revision_id,
            page_index=view.page_index,
            view=view.seq,
            job_id=view.job_id,
            label=label,
            state=None if weak else "done",
            note=f"Привязка {view.binding_status}, ×1",
        )
        self.parts.append(
            VorElementContribution(
                element_id=e.element_id,
                discipline="AR",
                source_authority="facade",
                building_key=view.group_key,
                section=view.section,
                revision_id=view.revision_id,
                page_index=view.page_index,
                view=view.seq,
                view_key=view.view_key,
                job_id=view.job_id,
                axes_label=view.axes_label,
                sheet_label=label,
                global_id=e.global_id,
                view_approved=True,
                sheet_state=None if weak else "done",
                resolution_source=view.binding_status,
                completeness_flags=("hold_do_not_guess",) if weak else (),
                quantities=[
                    VorQuantityRead(unit=k, value=v)
                    for k, v in work.values.items()
                    if v is not None
                ],
            )
        )

    def _sum(self, *, accepted: bool | None = None) -> list[VorQuantityRead]:
        values: dict[VorQuantityUnit, list[float]] = defaultdict(list)
        for part in self.parts:
            if accepted is not None and (part.sheet_state == "done") != accepted:
                continue
            for amount in part.quantities:
                values[amount.unit].append(amount.value)
        return [
            VorQuantityRead(unit=k, value=round(fsum(v), 4))
            for k, v in values.items()
            if k not in self.missing
        ]

    def read(self, key: str) -> VorObjectRead:
        incomplete = self.incomplete or bool(self.missing)
        return VorObjectRead(
            kind="facade",
            group_key=key,
            discipline="AR",
            source_authority="facade",
            title=self.title,
            quantities=self._sum(),
            sources=list(self.sources.values()),
            contributions=tuple(self.parts),
            trace_count=len(self.parts),
            incomplete=incomplete,
            verification_status="hold_do_not_guess"
            if self.hold
            else ("incomplete" if incomplete else "verified"),
            completeness_flags=("hold_do_not_guess",) if self.hold else (),
            note="Глубина откоса не задана" if self.missing else None,
            split=ProjectVolumeSplitRead(
                accepted=self._sum(accepted=True),
                review=self._sum(accepted=False),
                accepted_incomplete=incomplete,
                review_incomplete=self.hold,
            ),
        )


def build_facade_objects(data: FacadeTakeoff | Sequence[FacadeObjects]) -> list[VorObjectRead]:
    report = data if isinstance(data, FacadeTakeoff) else build_takeoff(data)
    groups: dict[str, _Group] = {}
    for view in report.views:
        for element in view.elements:
            for work in _works(element):
                key = facade_key(work.kind, *work.identity)
                groups.setdefault(key, _Group(work.title)).add(view, element, work)
    return [group.read(key) for key, group in sorted(groups.items())]


class FacadeTakeoffRead(FacadeTakeoff):
    objects: list[VorObjectRead]
    unavailable: list[VorKindUnavailableRead]


def takeoff_read(data: Sequence[FacadeObjects]) -> FacadeTakeoffRead:
    from app.services import vor_fill

    report = build_takeoff(data)
    objects = vor_fill.build_objects([], [], facades=report)
    missing = vor_fill.unavailable_kinds(
        objects, sheets_count=0, mop_zones_count=0, facade_views_count=len(data)
    )
    return FacadeTakeoffRead(
        views=report.views,
        incomplete=report.incomplete,
        warnings=report.warnings,
        objects=objects,
        unavailable=[r for r in missing if r.kind == "facade"],
    )
