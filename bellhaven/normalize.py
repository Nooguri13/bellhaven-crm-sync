"""Address, name and phone normalisation. Pure functions, no I/O."""
import re
from difflib import SequenceMatcher

_STREET = {
    "street": "st", "avenue": "ave", "road": "rd", "drive": "dr", "lane": "ln",
    "boulevard": "blvd", "pike": "pk", "highway": "hwy", "court": "ct", "place": "pl",
    "parkway": "pkwy", "circle": "cir", "square": "sq", "north": "n", "south": "s",
    "east": "e", "west": "w", "northwest": "nw", "northeast": "ne",
    "southwest": "sw", "southeast": "se", "saint": "st",
}
_NAME = {"centre": "center", "rehab": "rehabilitation", "healthcare": "health care"}
_NAME_STOP = {"the", "of", "at", "and"}


def _words(s):
    return re.sub(r"[^a-z0-9 ]", " ", (s or "").lower().replace("&", " and ")).split()


def street(s):
    return " ".join(_STREET.get(w, w) for w in _words(s))


def is_po_box(s):
    return bool(re.match(r"\s*p\.?\s*o\.?\s*box", s or "", re.I))


def city(s):
    return " ".join(_words(s))


def phone(s):
    return re.sub(r"\D", "", s or "")[-10:]


def name(s):
    """Name key that ignores spelling variants (Centre/Center, Rehab, &, the/of/at)."""
    out = " ".join(_NAME.get(w, w) for w in _words(s)).split()
    return " ".join(w for w in out if w not in _NAME_STOP)


def name_similarity(a, b):
    return round(SequenceMatcher(None, name(a), name(b)).ratio(), 2)


def same_address(a, b):
    """Same street + state, and city or zip agrees (so one typo is survivable)."""
    if not a["street"] or is_po_box(a["street"]) or street(a["street"]) != street(b["street"]):
        return False
    return a["state"] == b["state"] and (city(a["city"]) == city(b["city"]) or a["zip"] == b["zip"])
