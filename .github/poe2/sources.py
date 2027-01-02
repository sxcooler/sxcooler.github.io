"""Read the League / Normal UI, current public price feeds and anonymous listings."""

from http.client import HTTPException
import json
from pathlib import Path
import re
import subprocess
import tempfile
import time
from urllib.parse import quote, urlencode

if __package__:
    from poe2_pricing import feeds
else:
    import feeds

ERRORS = (OSError, HTTPException, ValueError, TypeError, KeyError)


def normal():
    script = Path(__file__).with_name("normal.mjs")
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as profile:
        return json.loads(
            subprocess.check_output(["node", str(script), profile], timeout=150)
        )


def prices():
    batches = {}
    for section in ("uniques", "currency", "items"):
        state, _ = feeds.request(feeds.FILTER + "v3/state-" + section + ".json")
        path = state[section]["league"]
        if not re.fullmatch(rf"v3/{section}/league-[0-9-]+\.json", path):
            raise ValueError("Unexpected PoE2Filter batch")
        rows, _ = feeds.request(feeds.FILTER + path)
        batches[section] = {r["name"].casefold(): r for r in rows}
        if not rows or len(batches[section]) != len(rows):
            raise ValueError("Empty or ambiguous batch")
        print(path, len(rows), flush=True)
    return batches


def ninja(league):
    quotes = []
    complete = 0
    for category in feeds.EXCHANGE + feeds.UNIQUES:
        route = (
            "exchange/current/overview"
            if category in feeds.EXCHANGE
            else "stash/current/item/overview"
        )
        url = feeds.NINJA + route + "?" + urlencode(dict(league=league, type=category))
        try:
            data, _ = feeds.request(url)
            part = list(feeds.ninja(data, category, int(time.time())))
            quotes.extend(dict(q, category=category) for q in part)
            complete += 1
        except ERRORS as exc:
            print("poe.ninja", category, type(exc).__name__, getattr(exc, "code", ""))
            if getattr(exc, "code", None) in (403, 429):
                break
        time.sleep(0.3)
    return (
        quotes,
        f"poe.ninja 覆盖 {complete}/{len(feeds.EXCHANGE + feeds.UNIQUES)} 类。",
    )


def trade(league, checks):
    # Read only the least expensive page per query. Discard accounts and private listing data.
    queries = [dict(name=name, type=base) for name, base in checks[:2]]
    queries.append(
        dict(
            filters={
                "type_filters": {"filters": {"rarity": {"option": "unique"}}},
                "trade_filters": {
                    "filters": {"price": {"min": 50, "option": "exalted"}}
                },
            }
        )
    )
    seen = set()
    offers = []
    done = 0
    for query in queries:
        try:
            response, _ = feeds.request(
                feeds.TRADE + "search/poe2/" + quote(league, safe=""),
                body={
                    "query": dict(query, status={"option": "securable"}),
                    "sort": {"price": "asc"},
                },
            )
            ids = response["result"][:10]
            if not ids:
                done += 1
                continue
            if not all(re.fullmatch("[A-Za-z0-9]+", k) for k in ids):
                raise ValueError("Invalid listing id")
            url = (
                feeds.TRADE
                + "fetch/"
                + ",".join(ids)
                + "?"
                + urlencode(dict(query=response["id"], realm="poe2"))
            )
            data, _ = feeds.request(url)
            now = int(time.time())
            for offer in data["result"]:
                if not offer or offer["id"] in seen:
                    continue
                seen.add(offer["id"])
                item = offer["item"]
                price = offer["listing"].get("price") or {}
                if item.get("name") and price.get("amount"):
                    offers.append(
                        (
                            item["name"],
                            item["typeLine"],
                            bool(item.get("corrupted")),
                            bool(item.get("mirrored")),
                            len(item.get("sockets", [])),
                            price["amount"],
                            price["currency"],
                            now,
                        )
                    )
            done += 1
        except ERRORS as exc:
            print("Trade2", type(exc).__name__, getattr(exc, "code", ""))
            break
        time.sleep(2)
    return (
        offers,
        f"Trade2 即刻购买查询 {done}/{len(queries)} 次，每次只取最低价前 10 条，取得 {len(offers)} 条挂牌。挂牌不代表成交。",
    )
