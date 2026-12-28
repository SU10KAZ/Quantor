"""Деление полного набора групп между исполнителями без повторного экспорта."""


def batches(sizes, slots=3):
    """Планировать самые крупные группы первыми. Вес — размер прошлого IFC в байтах."""
    if (
        type(slots) is not int
        or slots < 1
        or any(not k or type(v) is not int or v <= 0 for k, v in sizes.items())
    ):
        raise ValueError("invalid_load")
    out = [[] for _ in range(min(slots, len(sizes)))]
    loads = [0] * len(out)
    for k in sorted(sizes, key=lambda x: (-sizes[x], x)):
        target = min(range(len(out)), key=loads.__getitem__)
        out[target].append(k)
        loads[target] += sizes[k]
    return out
