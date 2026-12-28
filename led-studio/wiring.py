"""Identify the LED wiring order of a device with a fixed shape.
The model catalog supplies the layout of a dome, cone, grid, or icicle string.
Each LED position has a fixed index, independent of the wiring order.
- Dome and cone use strand * per_strand + k. k is 0 at the top.
- Dome k is per_strand - 1 at the rim. Cone star positions follow the strand positions.
- Grid uses column * rows + row. Column 0 is at the left. Row 0 is at the top.
- Icicle positions go through the drops from the left, from top to bottom in each drop.
A wiring list gives the position indices in wire order. wiring[0] is the first LED on the wire.
The manufacturer app can use section numbers without the wiring order. The light translates them into LED positions.
In the Setup Wizard, select Find the order on the light to test each section.
Select the position that lights up. solve() uses the selections to identify the order.
This module does not send requests to the light.
"""
import math

# Use clockwise strand numbers in the top view of a dome or cone.
# The wire can go in either direction around the light.
WAYS = ((1, "", "clockwise seen from above"), (-1, "-anticlockwise", "anticlockwise seen from above"))

DOME = (("snake-from-rim", "Strand by strand, zig-zag: up the first strand from the rim, down the next"),
        ("snake-from-top", "Strand by strand, zig-zag: down the first strand from the top, up the next"),
        ("from-rim", "Each strand from the rim up to the top"),
        ("from-top", "Each strand from the top down to the rim"))
CONE = (("from-top", "Each strand from the top down to the ground"),
        ("from-bottom", "Each strand from the ground up to the top"),
        ("snake-from-top", "Strand by strand, zig-zag: down the first strand, up the next"),
        ("snake-from-bottom", "Strand by strand, zig-zag: up the first strand, down the next"))
GRID = (("columns-snake", "Drop by drop, zig-zag", True, True),
        ("columns", "Each drop the same way", True, False),
        ("rows-snake", "Row by row, zig-zag", False, True),
        ("rows", "Each row the same way", False, False))
ICICLE = (("drops-from-left", "Drop by drop from the left end, each from the top down", False, False),
          ("drops-from-right", "Drop by drop from the right end, each from the top down", True, False),
          ("drops-from-left-upward", "Drop by drop from the left end, each from its tip up", False, True),
          ("drops-from-right-upward", "Drop by drop from the right end, each from its tip up", True, True))
CORNERS = (("", "top left", False, False), ("-from-right", "top right", True, False),
           ("-from-bottom", "bottom left", False, True), ("-from-bottom-right", "bottom right", True, True))


def drops(form):
    """Return the LED count of each icicle drop, from the left. Repeat the length pattern as necessary.
    """
    pattern = [max(1, int(n)) for n in (form.get("pattern") or [5])]
    return [pattern[d % len(pattern)] for d in range(max(1, int(form["drops"])))]


def count(form):
    """Return the LED position count for the layout."""
    if form["shape"] == "icicle":
        return sum(drops(form))
    if form["shape"] == "grid":
        return max(1, int(form["columns"])) * max(1, int(form["rows"]))
    strands, per = max(3, int(form["strands"])), max(1, int(form["per_strand"]))
    return strands * per + (max(0, int(form.get("topper") or 0)) if form["shape"] == "cone" else 0)


def spots(form, grid=None):
    """Return (x, height, z) coordinates in layout units. The setup code converts them to map units."""
    places = []
    if form["shape"] == "icicle":
        # Place drops of different lengths below the top line.
        # Use catalog spacing for the drops and LEDs. If spacing is unknown, use equal intervals.
        try:
            across, down = float((grid or {}).get("across") or 1), float((grid or {}).get("down") or 1)
        except (TypeError, ValueError, AttributeError):
            across, down = 1.0, 1.0
        for d, many in enumerate(drops(form)):
            for k in range(many):
                places.append((d * across, -(k + 1) * down, 0.0))
        return places
    if form["shape"] == "dome":
        # Place strands from the top hub to the rim at rim_deg from the top.
        # Space the LEDs evenly along each strand. Offset alternate strands by half the LED spacing for the diamond pattern.
        strands, per = max(3, int(form["strands"])), max(1, int(form["per_strand"]))
        rim = math.radians(min(175.0, max(30.0, float(form.get("rim_deg") or 150))))
        for i in range(strands):
            turn = 2 * math.pi * i / strands
            for k in range(per):
                angle = rim * (k + 0.5 + 0.5 * (i % 2)) / (per + 0.5)
                places.append((math.sin(angle) * math.cos(turn), math.cos(angle), math.sin(angle) * math.sin(turn)))
    elif form["shape"] == "cone":
        # Place cone strands from the top hub to the ground ring.
        # Space the LEDs equally along the strands and place star LEDs around the outline in a front view.
        # Use meters for the full height, ground width, and star height.
        strands, per = max(3, int(form["strands"])), max(1, int(form["per_strand"]))
        topper = max(0, int(form.get("topper") or 0))
        tall, base = float(form["height_m"]), float(form["base_m"])
        star = min(tall / 3, float(form.get("star_m") or 0)) if topper else 0.0
        top = tall - star                                   # where the strands meet, below the star
        for i in range(strands):
            turn = 2 * math.pi * i / strands
            for k in range(per):
                down = (k + 0.5) / per                      # how far down the strand, 0 at the top to 1 at the ground
                places.append((base / 2 * down * math.cos(turn), top * (1 - down), base / 2 * down * math.sin(turn)))
        for j in range(topper):                             # round the outline from the top point, points and dips in turn
            reach = star / 2 * (1.0 if j % 2 == 0 else 0.45)
            angle = math.pi / 2 - 2 * math.pi * j / topper
            places.append((reach * math.cos(angle), top + star / 2 + reach * math.sin(angle), 0.0))
    else:
        # Place vertical drops in order from the left and LEDs from top to bottom.
        # Use the catalog spacing, or equal spacing if it is unknown.
        cols, rows = max(1, int(form["columns"])), max(1, int(form["rows"]))
        try:
            across, down = float((grid or {}).get("across") or 1), float((grid or {}).get("down") or 1)
        except (TypeError, ValueError, AttributeError):
            across, down = 1.0, 1.0
        for c in range(cols):
            for r in range(rows):
                places.append((c * across, (rows - 1 - r) * down, 0.0))
    return places


def flat(form, grid=None):
    """Return a flat view of the layout for selection in the Setup Wizard.
    "spots" contains x and down coordinates from 0 to 1. "wide" gives the width-to-height ratio.
    The result includes the edges. A dome or cone uses a top view with the hub in the center.
    A grid uses a front view.
    """
    out = []
    if form["shape"] == "icicle":
        lengths = drops(form)
        longest = max(lengths)
        for d, many in enumerate(lengths):
            for k in range(many):
                out.append([round((d + 0.5) / len(lengths), 5), round((k + 0.5) / longest, 5)])
        return {"spots": out, "wide": 4.0, "view": "Seen from the front: the line along the top, its drops hanging down. The drops are drawn longer than they are, to be clicked on."}
    if form["shape"] == "grid":
        cols, rows = max(1, int(form["columns"])), max(1, int(form["rows"]))
        try:
            across, down = float((grid or {}).get("across") or 1), float((grid or {}).get("down") or 1)
        except (TypeError, ValueError, AttributeError):
            across, down = 1.0, 1.0
        for c in range(cols):
            for r in range(rows):
                out.append([round((c + 0.5) / cols, 5), round((r + 0.5) / rows, 5)])
        return {"spots": out, "wide": round(min(4.0, max(0.25, (cols * across) / (rows * down))), 3),
                "view": "Seen from the front: the top row is the top of the light."}
    strands, per = max(3, int(form["strands"])), max(1, int(form["per_strand"]))
    cone = form["shape"] == "cone"
    for i in range(strands):
        turn = 2 * math.pi * i / strands
        for k in range(per):
            reach = 0.2 + 0.78 * (k + 0.5) / per if cone else (k + 0.5 + 0.5 * (i % 2)) / (per + 0.5) * 0.98
            out.append([round(0.5 + 0.5 * reach * math.cos(turn), 5), round(0.5 + 0.5 * reach * math.sin(turn), 5)])
    topper = max(0, int(form.get("topper") or 0)) if cone else 0
    for j in range(topper):                                 # the star, drawn small in the middle, its top point up
        reach = 0.14 if j % 2 == 0 else 0.07
        angle = -math.pi / 2 + 2 * math.pi * j / topper
        out.append([round(0.5 + 0.5 * reach * math.cos(angle), 5), round(0.5 + 0.5 * reach * math.sin(angle), 5)])
    return {"spots": out, "wide": 1.0,
            "view": ("Seen from above: the top of the tree is in the middle (with its star drawn small there), the ground round the edge."
                     if cone else "Seen from above: the hub on top is in the middle, the rim round the edge.")}


def usual(form):
    """Return the usual wiring orders for the layout as {"id", "label", "start", "wiring"}.
    For a round light, "start" is the first strand. This position depends on the installation angle.
    The ID does not include this position. The catalog and wizard use the IDs without "-anticlockwise" or a grid corner.
    """
    out = []
    if form["shape"] == "icicle":
        lengths = drops(form)
        first = [sum(lengths[:d]) for d in range(len(lengths))]        # the spot of each drop's top LED
        for name, words, right, upward in ICICLE:
            wiring = []
            for d in (range(len(lengths) - 1, -1, -1) if right else range(len(lengths))):
                run = range(first[d], first[d] + lengths[d])
                wiring += list(reversed(run)) if upward else list(run)
            out.append({"id": name, "label": words, "start": 0, "wiring": wiring})
        return out
    if form["shape"] == "grid":
        cols, rows = max(1, int(form["columns"])), max(1, int(form["rows"]))
        for base, words, by_column, snake in GRID:
            for tail, corner, right, bottom in CORNERS:
                wiring = []
                outer, inner = (cols, rows) if by_column else (rows, cols)
                for m in range(outer):
                    back = snake and m % 2 == 1
                    for j in range(inner):
                        j = inner - 1 - j if back else j
                        c, r = (m, j) if by_column else (j, m)
                        c, r = (cols - 1 - c if right else c), (rows - 1 - r if bottom else r)
                        wiring.append(c * rows + r)
                out.append({"id": base + tail, "label": "%s, starting at the %s" % (words, corner), "start": 0, "wiring": wiring})
        return out
    strands, per = max(3, int(form["strands"])), max(1, int(form["per_strand"]))
    cone = form["shape"] == "cone"
    topper = max(0, int(form.get("topper") or 0)) if cone else 0
    star = list(range(strands * per, strands * per + topper))
    for base, words in (CONE if cone else DOME):
        # Select strands that start at the top: all, none, or alternate strands. m counts preceding strands.
        from_top = (lambda m: True) if base == "from-top" else (lambda m: False) if base in ("from-rim", "from-bottom") \
            else (lambda m: m % 2 == 0) if base == "snake-from-top" else (lambda m: m % 2 == 1)
        for step, tail, way in WAYS:
            for start in range(strands):
                tree = []
                for m in range(strands):
                    i = (start + step * m) % strands
                    run = range(per) if from_top(m) else range(per - 1, -1, -1)
                    tree += [i * per + k for k in run]
                label = "%s; strands taken %s" % (words, way)
                if not cone:
                    out.append({"id": "strands-" + base + tail, "label": label, "start": start, "wiring": tree})
                    continue
                out.append({"id": "strands-%s-star-last%s" % (base, tail), "label": label + ("; then the star" if topper else ""), "start": start, "wiring": tree + star})
                if topper:
                    out.append({"id": "strands-%s-star-first%s" % (base, tail), "label": "The star first; then: " + label, "start": start, "wiring": star + tree})
    return out


def named(form, order):
    """Return the wiring order for an ID, starting at strand 0, or None."""
    return next((u["wiring"] for u in usual(form) if u["id"] == order and u["start"] == 0), None)


def sound(wiring, total):
    """Check that the wiring list contains each of the total LED positions exactly once."""
    return (isinstance(wiring, list) and len(wiring) == total and all(isinstance(s, int) and not isinstance(s, bool) for s in wiring)
            and sorted(wiring) == list(range(total)))


def runs(total, parts):
    """Divide total LEDs across parts colors in wire order.
    Return (first, end) for each color, where end is exclusive. See GoveeLight.squeezed.
    """
    return [(k * total // parts, (k + 1) * total // parts) for k in range(parts)]


def solve(form, parts, clicks, tried=()):
    """Identify an installed light's wiring order from LED selections.
    parts is the number of colors in one frame. One color controls a range of LEDs.
    Each (k, spot) pair in clicks identifies a lit position for color k. tried lists rejected wiring IDs.
    "left" counts the compatible orders. "next" gives the next color to show, or None.
    "found" gives the order if one remains or if one-color steps cannot separate the remaining orders.
    In the second case, "others" counts the other orders. "none" is True if no order matches.
    """
    total = count(form)
    parts = max(1, min(int(parts), total))
    spans = runs(total, parts)
    clicks = [(int(k), int(s)) for k, s in clicks if 0 <= int(k) < parts]
    kinds = {}                                              # wirings that light the very same LEDs for every color are one answer
    for u in usual(form):
        if u["id"] in tried:
            continue
        if all(s in u["wiring"][spans[k][0]:spans[k][1]] for k, s in clicks):
            kinds.setdefault(tuple(frozenset(u["wiring"][a:b]) for a, b in spans), u)
    left = list(kinds.items())
    if not left:
        return {"left": 0, "next": None, "found": None, "none": True}
    if len(left) == 1:
        return {"left": 1, "next": None, "found": dict(left[0][1], others=0), "none": False}
    if not clicks:
        return {"left": len(left), "next": 0, "found": None, "none": False}      # begin where the wire begins
    # Choose the color that leaves the fewest possible orders in the worst case.
    # If colors give equal worst cases, select the one with the lowest average number of orders.
    # With long color ranges, two orders can share lit LEDs for every test. A selection outside their shared range distinguishes them.
    asked = {k for k, _ in clicks}
    best, least = None, (len(left), float(len(left)))
    for k in range(parts):
        if k in asked:
            continue
        seen = {}
        for lit, _ in left:
            for s in lit[k]:
                seen[s] = seen.get(s, 0) + 1
        score = (max(seen.values()), sum(v * v for v in seen.values()) / sum(seen.values()))
        if score < least and score[1] < len(left) - 1e-9:
            best, least = k, score
            if score[0] == 1:
                break
    if best is None:                                        # nothing more that lighting one color can tell
        return {"left": len(left), "next": None, "found": dict(left[0][1], others=len(left) - 1), "none": False}
    return {"left": len(left), "next": best, "found": None, "none": False}
