"""Publish only validated PoE2 data to a dedicated subtree of an existing Pages site."""

import argparse
from collections import Counter, defaultdict
from hashlib import sha256
from http.client import HTTPException
import time
from datetime import date, datetime, timedelta, timezone
from html import escape
from html.parser import HTMLParser
import json
import math
import os
from pathlib import Path
import re
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

if __package__:
    from poe2_pricing import exchange
    from poe2_pricing.history import (
        canonical,
        checked,
        combine,
        curate,
        placeholder,
        references,
        split_report,
    )
else:  # The Pages repo contains only this script, the pure parser, dictionary and template.
    import exchange
    from history import (
        canonical,
        checked,
        combine,
        curate,
        placeholder,
        references,
        split_report,
    )

ASSETS = Path(__file__).resolve().parent
BEIJING = timezone(timedelta(hours=8))
MAX_SIZE = 16 * 1024 * 1024
DOWNLOAD_HOSTS = {"drive.google.com", "drive.usercontent.google.com"}
EXCHANGE_URL = "https://web.poecdn.com/api/currency-exchange/poe2/"


def download(file_id, opener=urlopen):
    if not re.fullmatch(r"[-_A-Za-z0-9]{10,128}", file_id):
        raise ValueError("Missing or invalid POE2_DRIVE_FILE_ID")
    url = "https://drive.google.com/uc?export=download&id=" + file_id
    with opener(url, timeout=35) as response:
        dest = urlsplit(response.url)
        if (
            response.status != 200
            or dest.scheme != "https"
            or dest.hostname not in DOWNLOAD_HOSTS
        ):
            raise ValueError("Drive login or unexpected download host")
        raw = response.read(MAX_SIZE + 1)
    if not raw or len(raw) > MAX_SIZE:
        raise ValueError("Empty or oversized report")
    return raw


class Description(HTMLParser):
    """Read plain text only. Never copy markup or code from a linked document."""

    def __init__(self, text):
        super().__init__()
        self.title = ""
        self.guide = []
        self.methods = []
        self.target = ""
        self.block = ""
        self.hidden = False
        self.feed(text)
        self.close()

    def handle_starttag(self, tag, attrs):
        if tag in ("style", "script"):
            self.hidden = True
        if tag == "title":
            self.target = "title"
        if tag == "section":
            self.block = dict(attrs).get("id")
        if (self.block, tag) in (("guide", "li"), ("methods", "p")):
            self.target = self.block
            getattr(self, self.target).append("")

    def handle_data(self, data):
        if self.hidden:
            return
        if self.target == "title":
            self.title += data
        elif self.target:
            getattr(self, self.target)[-1] += data

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.hidden = False
        if tag in ("title", "p", "li", "section"):
            self.target = ""
        if tag == "section":
            self.block = ""


def report_date(title):
    dates = re.findall(r"(?<!\d)(\d{4})[-年](\d{1,2})[-月](\d{1,2})日?(?!\d)", title)
    if len(dates) != 1:
        raise ValueError("Expected a single report date in the title")
    return date(*map(int, dates[0]))


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def https_link(value):
    if not isinstance(value, str) or re.search(r'[\s\\<>"\x00-\x1f]', value):
        return ""
    dest = urlsplit(value)
    if dest.scheme != "https" or not dest.hostname or dest.username or dest.password:
        return ""
    return value


def listings(main, watch):
    """Keep a small allowlist of display fields. No Drive metadata is published."""
    out = []
    for row in main:
        name = row["en"].strip()
        cat = row["cat"].strip()
        base = (row.get("base") or "—").strip()
        ex = row.get("e")
        if not cat:
            raise ValueError("Invalid category")
        item = {
            k: str(row.get(k) or "")
            for k in (
                "zh",
                "baseZh",
                "alias",
                "tier",
                "dbPath",
                "v",
                "variant",
                "priceSource",
                "tm",
                "detail",
                "t",
                "liq",
                "reason",
                "latest",
                "got",
                "method",
            )
        }
        item.update(en=name, cat=cat, base=base, e=ex, url=https_link(row.get("url")))
        pos = row.get("pos")
        item["pos"] = pos if type(pos) is int and pos >= 0 else len(out)
        other = row.get("otherE")
        if type(other) in (int, float) and math.isfinite(other) and other > 0:
            item["otherE"] = other
        if "type" in row and not re.search(
            r"\btype\s*[:=：]", item["priceSource"], re.I
        ):
            item["priceSource"] += f" type={row['type']}"
        if placeholder(item["tm"]) and re.fullmatch(r"\d{14}", item["t"]):
            t = item["t"]
            item["tm"] = f"{t[4:6]}月{t[6:8]}日 {t[8:10]}:{t[10:12]}"
        for field in ("zh", "baseZh", "v", "tm"):
            item[field] = item[field] or "—"
        item["liq"] = item["liq"] or "未知"
        item["got"] = item["got"] or item["method"][:20] or "待核"
        item["dbPath"] = item["dbPath"].lstrip("/")
        out.append(item)
    out.sort(key=lambda r: -(r["e"] or 0))
    for i, row in enumerate(out, 1):
        row["n"] = i
    other = []
    for row in watch:
        if (
            not isinstance(row, list)
            or len(row) < 7
            or not isinstance(row[0], str)
            or not row[0].strip()
        ):
            raise ValueError("Invalid watch row")
        other.append([str(x) if x is not None else "—" for x in row[:7]])
    return out, other


def rate(text, unit):
    match = re.search(
        r"\b1\s*" + unit + r"\s*[=≈]\s*([\d,]+(?:\.\d+)?)\s*e\b", text, re.I
    )
    if match:
        number = float(match[1].replace(",", ""))
        if math.isfinite(number) and number > 0:
            return number
    return None


def values(text, desc, day, league, main, watch):
    unique = sum(r["cat"] == "传奇" for r in main)

    def currency(name, unit):
        return next((r["e"] for r in main if r["en"] == name and r["e"]), None) or rate(
            text, unit
        )

    divine = currency(exchange.DIVINE, "d")
    chaos = currency(exchange.CHAOS, "c")
    guide = desc.guide or [r["en"] + " · " + r["got"] for r in main[:4]]
    lines = desc.methods or [
        "保留 Normal 分栏，其他来源补充单件超过 50 e 的物品。各项报价单独列明来源。",
        "这份日档只给查价工具补充本季入选记录和获取方式。当前报价由工具单独刷新。",
    ]
    return dict(
        DATE=day,
        STAMP=day,
        SUFFIX="",
        LEAGUE=escape(league),
        TOTAL=len(main),
        UNIQUE=unique,
        OTHER=len(main) - unique,
        WATCH=len(watch),
        EXCHANGE="",
        DIVINE=f"{divine:g}" if divine else "—",
        CHAOS=f"{chaos:g}" if chaos else "—",
        GUIDE="".join("<li>" + escape(t.strip()) + "</li>" for t in guide if t.strip()),
        DETAILS="".join(
            "<div><p>" + escape(t.strip()) + "</p></div>" for t in lines if t.strip()
        ),
        DATA=encode([main, watch]).replace("<", r"\u003c"),
    )


def render(fields, nav):
    template = (ASSETS / "poe2_daily_template.html").read_text("utf8")
    return re.sub(
        r"@@([A-Z]+)@@", lambda m: nav if m[1] == "NAV" else str(fields[m[1]]), template
    )


def identity(row):
    r = canonical(
        dict(name=row["en"], base=row["base"] if row["cat"] == "传奇" else "")
    )
    return r["name"], r["base"]


def complete_metadata(rows, archive, days, league, tw):
    """Use only matching static information. Never copy a past price or volume."""
    missing = defaultdict(list)
    for row in rows:
        if placeholder(row.get("method") or row.get("got")):
            missing[identity(row)].append(row)
    for day in sorted(days, reverse=True):
        if not missing:
            break
        old, _ = split_report((archive / (day + ".html")).read_bytes(), league)
        for prev in old:
            key = identity(prev)
            if key in missing and not placeholder(prev.get("method")):
                for target in missing.pop(key):
                    for field in ("got", "method", "url"):
                        target[field] = prev.get(field) or ""
    for row in rows:
        name, base = identity(row)
        if not row.get("method") and placeholder(row.get("got")):
            if row.get("liq") == "有成交":
                row.update(
                    got="交易所兑换", method="该品种在本次官方交易所统计窗口内有成交。"
                )
            else:
                row.update(got="待核", method="具体获取条件待核。")
        for field, k in (("zh", name), ("baseZh", base)):
            if k and placeholder(row.get(field)) and k in tw:
                row[field] = tw[k]


def fetch_hour(start):
    url = EXCHANGE_URL + str(start)
    with urlopen(
        Request(url, headers={"User-Agent": "PoE2PricePanel/1.0"}), timeout=9
    ) as response:
        if response.status != 200:
            raise ValueError("Invalid exchange response")
        return json.loads(response.read(MAX_SIZE))


def liquidity(rows, watch, ids, end, league, fetch=fetch_hour):
    """Discover exchange-only items and attach evidence without shrinking the report."""
    volumes = defaultdict(Counter)
    quotes = {}
    hours = 0
    for start in range(end - 3600, end - 86401, -3600):
        try:
            data = fetch(start)
            entries = list(exchange.trades(data, league, start))
            if not entries:
                continue
            if start == end - 3600:
                quotes = {n: ex for n, ex, _ in exchange.prices(entries, ids)}
            exchange.count_volume(entries, ids, start, volumes)
            hours += 1
        except (OSError, ValueError, TypeError, KeyError, HTTPException) as exc:
            if getattr(exc, "code", 0) in (403, 429):
                break
    last = datetime.fromtimestamp(end, BEIJING)
    window = f"北京时间 {last - timedelta(days=1):%m月%d日 %H:%M} 至 {last:%m月%d日 %H:%M}，覆盖 {hours}/24 小时"
    named = defaultdict(set)
    for native in volumes:
        if native in ids:
            named[ids[native]].add(native)
    plain = {
        r["en"]: r for r in rows if r["cat"] != "传奇" and r["v"] in ("—", "-", "")
    }
    added = set()
    for native, val in quotes.items():
        name = ids[native]
        if len(named[name]) != 1:
            continue
        row = plain.get(name)
        if row is None:
            if val <= 50:
                continue
            row = dict(en=name, cat="交易所", v="—", url=EXCHANGE_URL + str(end - 3600))
            rows.append(row)
            added.add(name)
        elif row["e"] is not None:
            note = f"GGG 成交均价 {val:,.4f} e（北京 {last - timedelta(hours=1):%m月%d日 %H:%M} 至 {last:%H:%M}）"
            if max(row["e"], val) >= 2 * min(row["e"], val):
                note += " · 价差达两倍，待核"
            if note not in row.get("latest", ""):
                row["latest"] = "\n".join(filter(None, (row.get("latest"), note)))
            row["otherE"] = max(row.get("otherE", 0), val)
            continue
        elif row.get("priceSource"):
            row["latest"] = "\n".join(
                filter(None, (row.get("latest"), row["priceSource"]))
            )
        row.update(
            e=val,
            priceSource="GGG 交易所 · 最近已结束小时成交均价",
            tm=last.strftime("%m月%d日 %H:%M"),
            detail=f"北京时间 {last - timedelta(hours=1):%Y年%m月%d日 %H:%M} 至 {last:%Y年%m月%d日 %H:%M}",
            t=last.strftime("%Y%m%d%H%M%S"),
        )
    watch[:] = [r for r in watch if r[0] not in added]
    for row in rows:
        name = row["en"]
        if row["cat"] == "传奇" or row["v"] not in ("—", "-", ""):
            if not row.get("reason"):
                row["reason"] = "交易所无法确认该单品或具体变体的成交。"
        elif len(named[name]) != 1:
            if not row.get("reason"):
                row["reason"] = window + "。没有可唯一匹配的成交 ID，保留未知。"
        else:
            native = next(iter(named[name]))
            v = volumes[native]
            qty = sum(v[k] for k in ("d", "e", "c", "other"))
            row["liq"] = "有成交"
            row["reason"] = (
                window
                + f"，{v['active']} 小时有成交，共 {qty:,} 件。按交易对计 d {v['d']:,}、e {v['e']:,}、c {v['c']:,}、其他 {v['other']:,}。"
                + ("低流动性，样本不足 5 件。" if qty < 5 else "")
            )
    return f"官方交易所 · {window}。按最近已结束小时成交均价补入 {len(added)} 件。成交量按物品 ID 统计，两端均为正，同小时同一交易对只计一次。"


def publish(
    site, raw, day, league, index, *, tw=None, ids=None, end=None, fetch=fetch_hour
):
    """Validate a previously downloaded HTML report before importing it."""
    text = raw.decode("utf-8-sig")
    desc = Description(text)
    if report_date(desc.title) != day:
        raise ValueError("Unexpected report date")
    supplied, others = split_report(raw, league)
    return publish_rows(
        site,
        day,
        league,
        index,
        supplied,
        others,
        desc,
        raw=raw,
        tw=tw,
        ids=ids,
        end=end,
        fetch=fetch,
    )


def publish_rows(
    site,
    day,
    league,
    index,
    supplied,
    others,
    desc,
    *,
    raw=None,
    tw=None,
    ids=None,
    end=None,
    fetch=fetch_hour,
):
    """Replace this day only, recompute the union, and keep the latest report at the index."""
    slug = league.lower().replace(" ", "-")
    if not re.fullmatch("[a-z0-9][a-z0-9-]*", slug):
        raise ValueError("Invalid league")
    main, watch = listings(*curate(supplied, others, index, current=True))
    folder = site / "poe2" / "prices"
    archive = folder / slug
    if any(p.is_symlink() for p in (site / "poe2", folder, archive)):
        raise ValueError("Invalid site layout")
    stamp = day.isoformat()
    batches = {
        p.stem: checked(json.loads(p.read_bytes()), allow_empty=True)
        for p in archive.glob("????-??-??.json")
    }
    for key in batches:
        if (
            date.fromisoformat(key).isoformat() != key
            or not (archive / (key + ".html")).is_file()
        ):
            raise ValueError("Incomplete day archive")
    digest = (
        "<!-- input-sha256 " + sha256(raw).hexdigest() + " -->"
        if raw
        else "<!-- poe2_daily -->"
    )
    same = archive / (stamp + ".html")
    if (
        end
        and stamp in batches
        and digest in same.read_text("utf8")
        and (folder / "season.json").is_file()
    ):
        print("Already archived this report")
        return
    if not main:
        raise ValueError("No report items")
    if end and ids:
        detail = liquidity(main, watch, ids, end, league, fetch)
        if detail not in desc.methods:
            desc.methods.insert(0, detail)
        main, watch = listings(main, watch)
    complete_metadata(
        main, archive, [d for d in batches if d <= stamp], league, tw or {}
    )
    daily = references(main, watch, index)
    batches[stamp] = daily
    days = sorted(batches)
    scope = json.dumps(["official", "standard", league], ensure_ascii=False)
    for previous in (archive / "season.json", folder / "season.json"):
        if previous.is_file():
            prior = json.loads(previous.read_bytes())
            if prior["scope"] == scope and not set(prior["days"]).issubset(days):
                raise ValueError("Refusing to remove existing dates")
    items = combine(*(batches[d] for d in days))
    package = encode(dict(version=1, scope=scope, days=days, items=items))
    fields = values(
        raw.decode("utf-8-sig") if raw else "", desc, stamp, league, main, watch
    )
    nav = '<nav class="sources" aria-label="日档"><a href="../">最新日报与历史日期</a></nav>'
    document = render(fields, nav) + digest
    if stamp != days[-1]:
        latest = (archive / (days[-1] + ".html")).read_text("utf8")
        if nav not in latest:
            raise ValueError("Unknown archive template")
    else:
        latest = document
    links = "".join(f'<a href="{slug}/{d}.html">{d}</a>' for d in reversed(days))
    menus = (
        f'<details class="notes"><summary>历史日报 · {len(days)} 天</summary>'
        f'<nav class="sources" aria-label="日档"><a href="{slug}/{days[-1]}.html" download>下载最新日报</a>'
        f'{links}<a href="season.json" download>下载赛季资料</a></nav></details>'
    )
    # Only replace explicit files. The git commit is the publication boundary.
    archive.mkdir(parents=True, exist_ok=True)
    outputs = {
        archive / (stamp + ".json"): encode(daily),
        archive / (stamp + ".html"): document,
        archive / "season.json": package,
        folder / "season.json": package,
        folder / "index.html": latest.replace(nav, menus, 1),
    }
    for dst in outputs:
        if dst.is_symlink():
            raise ValueError("Unexpected symlink")
    for dst, content in outputs.items():
        dst.write_text(content, "utf8", newline="\n")
    return dict(
        day=stamp, main=len(main), watch=len(watch), days=len(days), items=len(items)
    )


def verify_live(site):
    base = "https://sxcooler.github.io/poe2/prices/"
    folder = site / "poe2" / "prices"
    version = os.getenv("GITHUB_RUN_ID", "check") + "-" + str(time.time_ns())
    for name in ("season.json", "index.html"):
        expected = (folder / name).read_bytes()
        with urlopen(base + name + "?run=" + version, timeout=15) as response:
            if response.status != 200 or response.read(len(expected) + 1) != expected:
                raise SystemExit("Published file differs: " + name)
    print("Published season and report verified")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--day", type=date.fromisoformat, default=datetime.now(BEIJING).date()
    )
    parser.add_argument("--source", type=Path)
    parser.add_argument("--site", type=Path, default=Path.cwd())
    parser.add_argument("--scheduled", action="store_true")
    parser.add_argument("--verify-live", action="store_true")
    args = parser.parse_args()
    if args.verify_live:
        verify_live(args.site)
        return
    if args.day > datetime.now(BEIJING).date():
        raise ValueError("Future report date")
    if __package__:
        from .prepare_poe2_pages import market_data

        cfg = market_data()
    else:
        cfg = json.loads((ASSETS / "market.json").read_bytes())
    raw = (
        args.source.read_bytes()
        if args.source
        else download(os.environ.get("POE2_DRIVE_FILE_ID", ""))
    )
    if (
        args.scheduled
        and report_date(Description(raw.decode("utf-8-sig")).title) < args.day
    ):
        print("::notice::Today's report is not available. Retaining existing archives.")
        return
    end = None
    if not args.source and args.day == datetime.now(BEIJING).date():
        end = int(time.time()) // 3600 * 3600
    result = publish(args.site, raw, args.day, **cfg, end=end)
    if result:
        print(encode(result))


if __name__ == "__main__":
    main()
