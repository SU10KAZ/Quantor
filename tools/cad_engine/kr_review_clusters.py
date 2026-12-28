"""Порядок ручной проверки: открытые карточки одного узла рядом. Ответы не переносятся.

Узел доказывают только прямые связи внутри одной группы и версии: общий gid или gid
другого элемента с открытой карточкой в related. Элементы объединяются, когда каждая
карточка одного прямо связана с каждой карточкой другого и посторонних связей нет.
Поэтому цепочки и плита под многими опорами в один узел не сливаются.
"""

import re
from collections import defaultdict
from itertools import combinations

SINGLE = "Отдельное замечание"
SAME_ELEMENT = "Замечания к одному элементу"
LINKED = "Элементы прямо связаны ссылкой в замечании"


def _order(row):
    view = str(row["view"])
    parts = re.split(r"(\d+)", view)
    natural = [int(t) if n % 2 else t for n, t in enumerate(parts)]
    return row["group"], natural, view, row["id"]


def _related(facts, i):
    fact = facts.get(i)
    if fact is None:
        return ()
    if fact.get("accepted") is not False:
        raise ValueError("accepted_fact")
    related = fact.get("related", [])
    if not isinstance(related, list):
        raise ValueError("invalid_related")  # noqa: TRY004 — единая ошибка входных данных
    return related


def clusters(rows, facts):
    """Каждая карточка попадает в результат ровно один раз, одиночки тоже."""
    if len({r["id"] for r in rows}) != len(rows):
        raise ValueError("duplicate_id")

    elements = defaultdict(list)
    for r in sorted(rows, key=_order):
        gid = r.get("gid") or ""
        # Без gid элемент не доказан: карточка остаётся одна.
        own = ("gid", gid) if gid.strip() else ("id", r["id"])
        version = (r.get("sha"), r.get("masks"), r.get("revision"))
        elements[(r["group"], version, own)].append(r)

    refs = {}
    near = {e: {e} for e in elements}
    for e, members in elements.items():
        group, version, (kind, _) = e
        for r in members:
            targets = {(group, version, ("gid", g)) for g in _related(facts, r["id"])}
            refs[r["id"]] = (
                {t for t in targets if t in elements and t != e}
                if kind == "gid"
                else set()
            )
            for t in refs[r["id"]]:
                near[e].add(t)
                near[t].add(e)

    def direct(a, b):
        return all(
            b in refs[x["id"]] or a in refs[y["id"]]
            for x in elements[a]
            for y in elements[b]
        )

    output = []
    used = set()
    for e in elements:
        if e in used:
            continue
        node = near[e]
        # Одинаковое окружение у всех: замкнутый узел без цепочек и посторонних связей.
        if not (
            all(near[t] == node for t in node)
            and all(direct(a, b) for a, b in combinations(node, 2))
        ):
            node = {e}
        used |= node
        members = sorted((r for t in node for r in elements[t]), key=_order)
        reason = SINGLE
        if len(node) > 1:
            reason = LINKED
        elif len(members) > 1:
            reason = SAME_ELEMENT
        output.append((_order(members[0]), [r["id"] for r in members], reason))
    return [
        {"ids": ids, "accepted": False, "reason": reason}
        for _, ids, reason in sorted(output)
    ]
