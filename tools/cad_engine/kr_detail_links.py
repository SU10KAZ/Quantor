"""Match complete plan elements and documented reconstructions to the same PDF key."""

from kr_pdf_detail import similarity, solid
from shapely import from_wkb


def detail_key(row, layers, patches):
    view, sep, rest = row["tag"].partition(":")
    key, sep, suffix = rest.rpartition(":")
    if view != row["view"] or not sep or ":" in key or not key:
        return None
    if suffix == "1":
        return view, key
    p = patches.get(row["tag"])
    if (
        suffix != "span"
        or not p
        or row["kind"] != "vertical"
        or p.get("kind") != "vertical"
        or p.get("basis") not in ("continuous", "underside")
    ):
        return None
    if (p["view"], p["z0"], p["z1"]) != (view, row["z0"], row["z1"]) or p["tag"] != row[
        "tag"
    ]:
        return None
    if len(layers) != 1 or layers[0][:2] != (p["z0"], p["z1"]):
        return None
    if similarity(solid(layers), from_wkb(p["shape"])) < 0.999999:
        return None
    return view, key
