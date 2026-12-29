"""One validated trade per league, hour and unordered pair of game IDs."""

from collections import defaultdict
from math import isfinite

DIVINE = "Divine Orb"
EXALTED = "Exalted Orb"
CHAOS = "Chaos Orb"


def positive(v):
    if type(v) not in (float, int) or not isfinite(v) or v <= 0:
        raise ValueError("Invalid rate or quantity")
    return v


def trades(data, league, start):
    if int(data["next_change_id"]) != start + 3600 or start % 3600:
        raise ValueError("Unexpected exchange window")
    seen = set()
    for row in data["markets"]:
        if row["league"] != league:
            continue
        a, b = row["market_pair"]
        sides = row["volume_traded"]
        pair = tuple(sorted((a, b)))
        if a == b or pair in seen or not sides.get(a) or not sides.get(b):
            continue
        va, vb = positive(sides[a]), positive(sides[b])
        seen.add(pair)
        yield a, b, va, vb


def prices(entries, names):
    pairs = []
    volume = defaultdict(int)
    for a, b, va, vb in entries:
        if a not in names or b not in names:
            continue
        pairs.append((a, b, va, vb))
        volume[a] += va
        volume[b] += vb
    by_name = defaultdict(set)
    for native in volume:
        by_name[names[native]].add(native)
    ambiguous = {name for name, ids in by_name.items() if len(ids) > 1}
    # Direct exchange markets establish the three anchor rates. Prefer a
    # liquid intermediate market over a thin direct market for costly items.
    rates = {EXALTED: 1.0}
    for a, b, va, vb in pairs:
        if names[b] == EXALTED:
            rates[names[a]] = vb / va
        if names[a] == EXALTED:
            rates[names[b]] = va / vb
    for a, b, va, vb in pairs:
        if names[a] in (DIVINE, CHAOS) and names[b] in (DIVINE, CHAOS):
            if names[b] in rates:
                rates.setdefault(names[a], rates[names[b]] * vb / va)
            if names[a] in rates:
                rates.setdefault(names[b], rates[names[a]] * va / vb)
    anchors = {
        k: v
        for k, v in rates.items()
        if k in (DIVINE, CHAOS, EXALTED) and k not in ambiguous
    }
    best = {}
    for a, b, va, vb in pairs:
        for x, y, n, m in ((a, b, va, vb), (b, a, vb, va)):
            if names[x] in ambiguous or names[y] in ambiguous:
                continue
            if names[y] not in rates or names[x] in anchors:
                continue
            score = (names[y] in anchors, n)
            if x not in best or score > best[x][0]:
                best[x] = (score, rates[names[y]] * m / n)
    for native, n in volume.items():
        name = names[native]
        ex = anchors.get(name) or best.get(native, (None, None))[1]
        if ex and name not in ambiguous:
            yield native, ex, n


def count_volume(entries, names, start, volumes):
    codes = {DIVINE: "d", CHAOS: "c", EXALTED: "e"}
    for a, b, va, vb in entries:
        for item, other, qty in ((a, b, va), (b, a, vb)):
            target = volumes[item]
            target[codes.get(names.get(other), "other")] += qty
            if target.get("last") != start:
                target["active"] += 1
                target["last"] = start
