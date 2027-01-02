"""Anonymous public feeds shared by the local price client and the daily report."""

import json
from urllib.error import HTTPError
from urllib.request import Request, urlopen

if __package__:
    from .exchange import positive
else:
    from exchange import positive

TRADE = "https://www.pathofexile.com/api/trade2/"
FILTER = "https://economy.poe2filter.com/"
NINJA = "https://poe.ninja/poe2/api/economy/"
EXCHANGE = (
    "Currency",
    "Runes",
    "Expedition",
    "Verisium",
    "UncutGems",
    "Ritual",
    "Fragments",
)
UNIQUES = tuple(
    "Unique" + k
    for k in (
        "Weapons",
        "Armours",
        "Accessories",
        "Jewels",
        "Flasks",
        "Charms",
        "Tablets",
        "SanctumRelics",
    )
)


def request(url, headers=None, body=None):
    req = Request(
        url,
        data=json.dumps(body).encode() if body else None,
        headers={
            "User-Agent": "PoE2PricePanel/1.0",
            "Content-Type": "application/json",
            **(headers or {}),
        },
    )
    try:
        with urlopen(req, timeout=8) as r:
            if r.status != 200:
                raise ValueError("Unexpected response")
            raw = r.read(24 * 1024 * 1024 + 1)
            if len(raw) > 24 * 1024 * 1024:
                raise ValueError("Response too large")
            return json.loads(raw), r.headers
    except HTTPError as exc:
        if exc.code != 304:
            raise
        return None, exc.headers


def ninja(data, category, at):
    core = data["core"]
    rate = 1 if core["primary"] == "exalted" else positive(core["rates"]["exalted"])
    if category in UNIQUES:
        for r in data["lines"]:
            if not r["baseType"] or not r["name"] or r["listingCount"] < 0:
                raise ValueError("Invalid unique")
            yield dict(
                name=r["name"],
                ex=positive(r["primaryValue"]) * rate,
                source="ninja",
                at=at,
                base=r["baseType"],
                corrupted=r.get("corrupted"),
                listings=r["listingCount"],
                suspect=r["listingCount"] == 0
                or (core["primary"] == "divine" and r["primaryValue"] >= 100_000),
            )
    else:
        names = {it["id"]: it["name"] for it in core.get("items", []) + data["items"]}
        for r in data["lines"]:
            yield dict(
                name=names[r["id"]],
                ex=positive(r["primaryValue"]) * rate,
                source="ninja",
                at=at,
            )
