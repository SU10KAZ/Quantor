import argparse
import hashlib
import json
import uuid
from dataclasses import replace
from datetime import datetime
from io import BytesIO
from pathlib import Path

import kr_review_profiles as rp
from app.contracts.cad_monolith import MonolithPagesFile
from app.contracts.cad_slab_preview import CadSheetBuildingRead
from app.services import model_ifc as writer
from app.services.cad_mask_ifc import plan_masks
from app.services.ifc_step import ifc_guid
from kr_beam_review import beams
from kr_ifc_audit_contacts import Contacts, Prism
from kr_model_report import report
from kr_occupied import occupied
from kr_pair_check import clashes
from kr_plate_zones import additions
from kr_recovery import recovery
from kr_retry import retry
from kr_section_pages import SectionBook
from kr_step_review import relocate
from shapely import Polygon, set_precision


def export(
    path: Path,
    target: Path,
    pid0: uuid.UUID,
    project: str,
    moment: datetime,
    masks: Path | None = None,
    *,
    sections: SectionBook | None = None,
    zones: bool = False,
    retry_pdf: Path | None = None,
    include_beams: bool = False,
    precise_voids: bool = False,
    support_targets: dict[str, int] | None = None,
):
    target.mkdir(exist_ok=True, parents=True)
    name = path.stem

    m = CadSheetBuildingRead.model_validate_json(path.read_bytes())
    if (
        m.accepted
        or any(v.frame != "volume" for v in m.views)
        or any(f.frame != "volume" for f in m.floors)
    ):
        raise ValueError("Ожидается черновик одной группы в местных осях")
    precision = {}
    pending = []
    if precise_voids:
        from kr_precise_voids import restore

        if (
            not masks
            or hashlib.sha256(masks.read_bytes()).hexdigest() != m.masks_sha256
        ):
            raise ValueError("Для точных отверстий нужны исходные маски")
        m, precision, pending = restore(
            m,
            MonolithPagesFile.model_validate_json(masks.read_bytes()),
            json.loads(masks.read_bytes())["source"]["pdf_sha256"],
        )
    plan = plan_masks(m, "volume")
    if not plan.buildings:
        raise ValueError("Группа не содержит тел")
    (b,) = plan.buildings

    # Повторный поиск опор тоже готовит контуры. Обе стадии должны
    # использовать одинаковую точность до первого вызова prepare.
    if precision:

        def mark(s):
            if s.key not in precision:
                return s
            return replace(
                s,
                precise_voids=True,
                props={
                    **s.props,
                    "Отверстия": "Исходные кольца до округления, 0,001 мм. Проверить по листу.",
                },
            )

        b = replace(
            b,
            storeys=[
                replace(st, solids=[mark(s) for s in st.solids]) for st in b.storeys
            ],
        )
    retried = []
    if retry_pdf:
        if (
            masks is None
            or hashlib.sha256(masks.read_bytes()).hexdigest() != m.masks_sha256
        ):
            raise ValueError("Повтор требует масок этой ревизии")
        b, retried = retry(
            b, m, MonolithPagesFile.model_validate_json(masks.read_bytes()), retry_pdf
        )
    records = []
    prisms = []
    solids = []
    slices = []
    for st in b.storeys:
        lo = len(solids)
        for s in st.solids:
            idx = len(solids)
            k = ifc_guid(
                uuid.uuid5(
                    pid0,
                    f"model-ifc/building/{b.key}/storey/{st.key}/element/{s.key}",
                )
            )
            o, shape = rp.prepare(s, name)
            poly = Polygon(s.shell, s.holes)
            solids.append(o)
            prisms.append(
                Prism(
                    idx,
                    "volume",
                    s.kind.endswith("slab"),
                    int(s.z_bottom),
                    int(s.z_top),
                    shape,
                    True,
                )
            )
            records.append(
                {
                    "gid": k,
                    "view": s.props["Вид"],
                    "tag": s.key,
                    "z0": s.z_bottom,
                    "z1": s.z_top,
                    "kind": s.kind,
                    "volume": shape.area * (s.z_top - s.z_bottom) / 1e9,
                    "changed": ("Контур" in o.props),
                    "delta_mm2": shape.area - poly.area,
                    "extra": len(o.extra_profiles),
                    "ambiguous": any(
                        t in s.props
                        for t in (
                            "Высота",
                            "Доля сечения в объёме тома",
                            "Площадь посчитана на другом листе, м²",
                        )
                    ),
                }
            )
        slices.append((st, lo, len(solids)))
    doc = None
    if masks is not None:
        raw = masks.read_bytes()
        if hashlib.sha256(raw).hexdigest() != m.masks_sha256:
            raise ValueError("Исходные маски не совпадают с моделью")
        doc = MonolithPagesFile.model_validate_json(raw)
        repeats = {}
        for page in doc.pages:
            plans = page.diagnostics.plan_views
            if plans is None:
                continue
            for v in plans.views:
                view = str(page.page) if v.roi is None else f"{page.page}.{v.roi}"
                for element, links in v.repeats.items():
                    for link in links:
                        repeats.setdefault((view, element, link.top_mm), []).append(
                            link
                        )
        rp.apply_repeats(solids, prisms, records, repeats)
    extra = {st.key: [] for st, _, _ in slices}
    zone_info = []
    rejected = []
    if zones:
        if doc is None:
            raise ValueError("Для участков нужны исходные маски")
        added, rejected = additions(m, doc, prisms, solids, records)
        moved, deferred = relocate(m, doc, prisms, solids, records)
        by_zone = {(r["view"], r["zone"]): r["reason"] for r in deferred}
        resolved = {(a.evidence["view"], a.evidence["zone"]) for a in moved}
        rejected = [
            {**r, "reason": by_zone.get((r["view"], r["zone"]), r["reason"])}
            for r in rejected
            if (r["view"], r["zone"]) not in resolved
        ]
        for a in [*added, *moved]:
            st = next(st for st, i, j in slices if i <= a.owner < j)
            solid = a.solid
            idx = len(solids)
            extra[st.key].append(idx)
            gid = ifc_guid(
                uuid.uuid5(
                    pid0,
                    f"model-ifc/building/{b.key}/storey/{st.key}/element/{solid.key}",
                )
            )
            solids.append(solid)
            prisms.append(
                Prism(
                    idx,
                    "volume",
                    True,
                    int(solid.z_bottom),
                    int(solid.z_top),
                    a.shape,
                    True,
                )
            )
            records.append(
                {
                    "gid": gid,
                    "view": a.evidence["view"],
                    "tag": solid.key,
                    "z0": solid.z_bottom,
                    "z1": solid.z_top,
                    "kind": solid.kind,
                    "volume": a.shape.area * (solid.z_top - solid.z_bottom) / 1e9,
                    "changed": a.evidence["normalized"],
                    "delta_mm2": -a.evidence["trimmed_mm2"],
                    "extra": len(solid.extra_profiles),
                    "ambiguous": False,
                    "zone": a.evidence["zone"],
                }
            )
            zone_info.append({**a.evidence, "gid": gid})
    profiles = [prism.polygon for prism in prisms]
    structural_count = len(records)
    beam_info = []
    if include_beams:
        if doc is None:
            raise ValueError("Для балок нужны исходные маски")
        added_beams, beam_info = beams(m, doc, prisms, solids, records)
        for parent, item, profile, row in added_beams:
            st = next(st for st, i, j in slices if i <= parent < j)
            gid = ifc_guid(
                uuid.uuid5(
                    pid0,
                    f"model-ifc/building/{b.key}/storey/{st.key}/element/{item.key}",
                )
            )
            extra[st.key].append(len(solids))
            solids.append(item)
            profiles.append(profile)
            row["gid"] = gid
            records.append(
                {
                    "gid": gid,
                    "view": row["view"],
                    "tag": item.key,
                    "z0": item.z_bottom,
                    "z1": item.z_top,
                    "kind": item.kind,
                    "volume": row["shape_m3"],
                    "changed": bool(row.get("trimmed_mm2")),
                    "delta_mm2": -(row.get("trimmed_mm2") or 0),
                    "extra": 0,
                    "ambiguous": False,
                }
            )
    proposals = {}
    if support_targets is not None:
        from kr_support_preview import preview

        if (
            not include_beams
            or not zones
            or not retry_pdf
            or not sections
            or not precise_voids
        ):
            raise ValueError("Нужна полная сборка с проверкой опор и балок")
        if any(
            (target / (name + suffix)).exists()
            for suffix in (".ifc", ".json", ".review.json")
        ):
            raise ValueError("Для пробы нужен отдельный выходной каталог")
        proposals = preview(records, solids, prisms, profiles, support_targets)
    contacts = Contacts(prisms, 0, 0)
    for p in prisms:
        if p.slab:
            continue
        c = contacts.check(p)
        info = records[p.index]
        info["missing"] = c.missing_exact
        body = solids[p.index]
        props = dict(body.props)
        for key, face, label in [
            ("bottom", c.bottom, "Снизу"),
            ("top", c.top, "Сверху"),
        ]:
            info[key] = {
                "slab": face.slab,
                "coverage": face.coverage,
                "neighbors": [
                    records[e.element]["gid"]
                    for e in face.evidence
                    if e.relation == "overlap"
                ],
            }
            props[label] = (
                "Совпадение сечения %.2f %%" % (100 * face.coverage)
                if face.coverage
                else "Примыкание не найдено в группе"
            )
        solids[p.index] = replace(body, props=props)
    building = replace(
        b,
        label=name
        + (" · ПРОБА ВЫСОТ · не для ВОР" if proposals else " · КР · предварительно"),
        storeys=tuple(
            replace(st, solids=tuple(solids[i:j] + [solids[k] for k in extra[st.key]]))
            for st, i, j in slices
        ),
    )

    if (target / path.name).resolve() == path.resolve():
        raise ValueError("Каталоги результата и исходных данных должны различаться")
    with BytesIO() as out:
        r = writer.model_ifc(
            [building],
            out,
            project_id=pid0,
            project_name=project
            + " · "
            + name
            + (" · ПРОБА ВЫСОТ" if proposals else ""),
            moment=moment,
            file_name=name + ".ifc",
            description="КР. Группа в местных осях. Не принято. Количества только для сверки геометрии.",
        )
        if r.skipped or sum(r.written.values()) != len(records):
            raise ValueError(f"Есть пропущенные части: {len(r.skipped)}")
        structural = records[:structural_count]
        check = report(m, doc, name, structural, prisms)
        # После округления вершин не округлять повторно точки пересечения рёбер.
        profiles = [set_precision(p, 0) for p in profiles]
        overlaps = clashes(
            (r["gid"], shape, r["z0"], r["z1"])
            for r, shape in zip(records, profiles, strict=True)
        )
        moved_ids = {row["gid"] for row in records if "step" in row}
        moved_ids.update(z["gid"] for z in zone_info if z.get("mode") == "relocated")
        if any(a in moved_ids or b in moved_ids for a, b in overlaps):
            raise ValueError("Перенос участка создал или сохранил пересечение")
        check["clashes"] = [
            {"pair": pair, "m3": value} for pair, value in overlaps.items()
        ]
        check["overlap_pair_sum_m3"] = sum(overlaps.values())
        check["occupied"] = occupied(records, profiles, overlaps)
        check["engineer_accepted"] = False
        if proposals:
            check["support_trials"] = proposals
        if pending:
            check["unresolved_voids"] = pending
        if precision:
            check["restored_voids"] = precision
        if include_beams:
            check["beams"] = beam_info
            check["elements"] = len(records)
            check["body_sum_m3"] += sum(r["volume"] for r in records[structural_count:])
        if len({r["gid"] for r in records}) != len(records):
            raise ValueError("Повтор GlobalId")
        if retry_pdf:
            check["retry"] = retried
        if zones:
            check["zones"] = {"added": zone_info, "skipped": rejected}
        if sections is not None:
            if doc is None:
                raise ValueError("Для сверки с PDF нужны исходные маски")
            check["recovery"] = recovery(m, doc, structural, prisms, sections)
        check["ifc_sha256"] = hashlib.sha256(out.getvalue()).hexdigest()
        ledger = json.dumps(records, ensure_ascii=False, allow_nan=False).encode()
        check["ledger_sha256"] = hashlib.sha256(ledger).hexdigest()
        payload = json.dumps(check, ensure_ascii=False, allow_nan=False).encode()
        (target / (name + ".ifc")).write_bytes(out.getvalue())
    (target / (name + ".json")).write_bytes(ledger)
    (target / (name + ".review.json")).write_bytes(payload)
    return len(records)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(
        description="Сверочная модель одной локальной группы КР"
    )
    parser.add_argument("model", type=Path)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--project-id", required=True, type=uuid.UUID)
    parser.add_argument("--name", required=True)
    parser.add_argument("--masks", type=Path)
    parser.add_argument(
        "--zones",
        action="store_true",
        help="Включить подтверждённые утолщения снизу в черновик",
    )
    parser.add_argument(
        "--pdf", type=Path, help="Сверка разрезов исходного PDF вместе с --masks"
    )
    parser.add_argument(
        "--moment", type=datetime.fromisoformat, required=True, help="UTC, ISO 8601"
    )
    parser.add_argument(
        "--retry-views",
        action="store_true",
        help="Повтор по векторным планам и узлам исходного PDF",
    )
    parser.add_argument(
        "--beams",
        action="store_true",
        help="Добавить проверенные части балок под плитами",
    )
    parser.add_argument(
        "--precise-voids",
        action="store_true",
        help="Восстановить повреждённые округлением кольца плит по исходным маскам",
    )
    parser.add_argument(
        "--support-options",
        type=Path,
        help="Только пробная выгрузка по проверке высот этой ревизии в новый каталог",
    )
    args = parser.parse_args()
    targets = None
    if args.support_options:
        from kr_height_options import selection

        base = CadSheetBuildingRead.model_validate_json(args.model.read_bytes())
        targets = selection(
            json.loads(args.support_options.read_bytes()),
            args.model.stem,
            base.revision_id,
            base.masks_sha256,
            base.source_sha256,
        )
    if args.retry_views and not args.pdf:
        parser.error("--retry-views требует --pdf")
    book = None
    if args.pdf:
        if not args.masks:
            parser.error("--pdf требует --masks")
        source = CadSheetBuildingRead.model_validate_json(args.model.read_bytes())
        book = SectionBook.read(args.pdf, source.source_sha256)
    print(
        export(
            args.model,
            args.folder,
            args.project_id,
            args.name,
            args.moment,
            args.masks,
            sections=book,
            zones=args.zones,
            include_beams=args.beams,
            precise_voids=args.precise_voids,
            support_targets=targets,
            retry_pdf=args.pdf if args.retry_views else None,
        )
    )
