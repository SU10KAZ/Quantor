"""Явная одиночная высотная отметка в заголовке плана АР."""

import re

_MARK = re.compile(r"\bотм\.?\s*([+−-]?)\s*(\d{1,3})[.,](\d{3})(?!\d)", re.IGNORECASE)
_VALUE = re.compile(r"(?<!\d)\d{1,3}[.,]\d{3}(?!\d)")


def heading(lines):
    titles = {
        " ".join(t.split()) for t in lines if re.search(r"\bплан\b", t, re.IGNORECASE)
    }
    if len(titles) != 1:
        return None
    title = titles.pop()
    m = _MARK.search(title)
    if not m or len(_VALUE.findall(title)) != 1:
        return None
    if re.match(
        r"\s*(?:[+−–—-]|до\b|\.\.|/|,\s*\d|и\s+\d)", title[m.end() :], re.IGNORECASE
    ):
        return None
    sign, whole, frac = m.groups()
    if not sign and int(whole + frac):
        return None
    return (-1 if sign in ("−", "-") else 1) * int(whole + frac)
