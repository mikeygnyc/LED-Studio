"""Read model and layout information from catalog.json.
An entry gives the manufacturer, model or family, length, LED count, and spacing.
The Scene Builder uses spacing to keep the length of a string when it bends.
The Setup Wizard uses catalog values for known models. It asks for missing values.
Each value has a source and a confidence level.
Owner means a measurement or report from an owner. Official means manufacturer documentation.
Retailer means a product listing. Community means information from another project.
Find an exact manufacturer and model match first. Then use the longest model family prefix.
For example, TWS250STP can match TWS if the full model has no entry.
"""
import json
import os

PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "catalog.json")
_cache = {"at": None, "data": {"models": [], "families": []}}


def load():
    """Load the catalog. Read it again only after a file change."""
    try:
        at = os.path.getmtime(PATH)
    except OSError:
        return _cache["data"]
    if at != _cache["at"]:
        try:
            with open(PATH, encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                def entries(key):
                    listed = data.get(key)
                    return [m for m in listed if isinstance(m, dict)] if isinstance(listed, list) else []
                _cache["data"] = {"models": entries("models"), "families": entries("families")}
        except (OSError, ValueError):
            pass                                    # a broken file: keep what was read before
        _cache["at"] = at
    return _cache["data"]


def find(make, model):
    """Find the catalog entry for one manufacturer and model, or return None."""
    make, model = str(make or "").lower(), str(model or "").strip().upper()
    if not make or not model:
        return None
    data = load()
    for entry in data["models"]:
        if str(entry.get("make", "")).lower() == make and str(entry.get("model", "")).upper() == model:
            return entry
    best = None
    for entry in data["families"]:
        code = str(entry.get("code", "")).upper()
        if str(entry.get("make", "")).lower() == make and code and model.startswith(code):
            if best is None or len(code) > len(str(best.get("code", ""))):
                best = entry
    return best


def spacing_cm(make, model, lights=0):
    """Return the spacing in centimeters, or 0 if it is unknown.
    lights is the number of positions that LED Studio controls.
    For a strip with sections, divide the length across the sections.
    This value is LED spacing only if each LED has a section.
    For other models, use the specified spacing or divide the length across the lights.
    If the family has length_varies, do not calculate spacing from a nominal length.
    """
    entry = find(make, model)
    if not entry:
        return 0
    try:
        length, own = float(entry.get("length_m") or 0), float(entry.get("spacing_cm") or 0)
    except (TypeError, ValueError, OverflowError):
        return 0
    if entry.get("length_varies") and not own:
        return 0
    if entry.get("driven") == "sections":
        return round(length * 100.0 / lights, 2) if length > 0 and lights > 1 else 0
    return round(own, 2) if own > 0 else (round(length * 100.0 / lights, 2) if length > 0 and lights > 1 else 0)


def usual_sections(make, model, most=255):
    """Return the known section count for setup, or 0 if it is unknown.
    A light can reject an unsupported frame size. An oversized frame can interrupt its network connection.
    """
    entry = find(make, model) or {}
    try:
        return int(entry.get("sections") or 0)
    except (TypeError, ValueError):
        return 0


def fixed_sections(make, model):
    """Return the hardware-tested section count from "accepts", or 0 if it is unknown.
    """
    entry = find(make, model) or {}
    try:
        return int(entry.get("sections") or 0) if entry.get("accepts") else 0
    except (TypeError, ValueError):
        return 0


def tries(make, model, most=100):
    """Return the section counts for test, with the most probable counts first.
    Use confirmed counts, then the LED count or even divisions of it.
    Then use multiples of the manufacturer app count and the common counts.
    Limit counts to most and to the known hardware limit.
    """
    entry = find(make, model) or {}
    out = []
    ic = pixels(make, model)

    def add(n):
        try:
            n = int(n)
        except (TypeError, ValueError):
            return
        top = min(most, int(entry.get("sections_most") or most)) if n != entry.get("sections") else 255
        if ic > 1:
            top = min(top, ic)                      # never more colors than it has LEDs (or bulbs) to show them
        if 1 <= n <= top and n not in out:
            out.append(n)
    add(entry.get("sections"))
    for n in entry.get("accepts") or []:
        add(n)
    # Try one section per LED or bulb if the light accepts a frame of that size.
    # Otherwise, try even divisions in descending section count, such as two or three LEDs per section.
    if ic > 1:
        add(entry.get("lan_sections"))                 # what another project found it to take: worth trying first
        for share in range(1, ic + 1):
            if ic % share == 0 and (ic // share >= 8 or share == 1):
                add(ic // share)
    app = entry.get("app_segments")
    if isinstance(app, int) and app > 0:
        for n in (app * 2, app * 4, app):
            add(n)
    for n in (20, 10, 15, 12, 40, 30):
        add(n)
    return out[:8]


def pixels(make, model):
    """Return the count of individually controlled LEDs or bulbs in the manufacturer app ("ic").
    LED Studio uses this count for drawing. Use 0 if the count is unknown.
    """
    entry = find(make, model) or {}
    try:
        n = int(entry.get("ic") or 0)
    except (TypeError, ValueError):
        return 0
    return n if 1 <= n <= 5000 else 0


def layout(make, model):
    """Return the fixed layout of a dome, grid, cone, or icicle string.
    Return None for lights that use a standard string layout.
    """
    found = (find(make, model) or {}).get("layout")
    return found if isinstance(found, dict) and found.get("shape") in ("dome", "grid", "cone", "icicle") else None


def fact(make, model, key, default=None):
    """Return the catalog value for the model, or the default."""
    entry = find(make, model) or {}
    return entry.get(key, default)


def knows_spacing(make, model):
    """Check if the model has sufficient data to calculate spacing from the light count."""
    entry = find(make, model) or {}
    return bool(entry.get("spacing_cm") or (entry.get("length_m") and not entry.get("length_varies")))
