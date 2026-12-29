"""Publish only validated PoE2 data to a dedicated subtree of an existing Pages site."""

import argparse
from datetime import date, datetime, timedelta, timezone
from html import escape
from html.parser import HTMLParser
import json
import math
import os
from pathlib import Path
import re
from urllib.parse import urlsplit
from urllib.request import urlopen

if __package__:
    from poe2_pricing.history import checked, combine, references, split_report
else:  # The Pages repo contains only this script, the pure parser, dictionary and template.
    from history import checked, combine, references, split_report

ASSETS = Path(__file__).resolve().parent
BEIJING = timezone(timedelta(hours=8))
MAX_SIZE = 16 * 1024 * 1024
DOWNLOAD_HOSTS = {"drive.google.com", "drive.usercontent.google.com"}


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
        ex = row["e"]
        if (
            not name
            or not cat
            or type(ex) not in (int, float)
            or not math.isfinite(ex)
            or ex <= 50
            or (cat == "传奇" and base in ("", "-", "—"))
        ):
            raise ValueError("Invalid price, item or unique base")
        item = {
            k: str(row.get(k) or "")
            for k in (
                "zh",
                "baseZh",
                "alias",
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
        for field in ("zh", "baseZh", "v", "tm"):
            item[field] = item[field] or "—"
        item["liq"] = item["liq"] or "未知"
        item["got"] = item["got"] or item["method"][:20] or "待核"
        item["dbPath"] = item["dbPath"].lstrip("/")
        out.append(item)
    out.sort(key=lambda r: -r["e"])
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
    divine = rate(text, "d") or next(
        (r["e"] for r in main if r["en"] == "Divine Orb"), None
    )
    chaos = rate(text, "c")
    guide = desc.guide or [r["en"] + " · " + r["got"] for r in main[:4]]
    lines = desc.methods or [
        "单件折合超过 50 e，按当日报告排序。时间、价格来源与获取条件可在表格中查看。",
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


def publish(site, raw, day, league, index):
    """Replace this day only, recompute the union, and keep the latest report at the index."""
    slug = league.lower().replace(" ", "-")
    if not re.fullmatch("[a-z0-9][a-z0-9-]*", slug):
        raise ValueError("Invalid league")
    text = raw.decode("utf-8-sig")
    desc = Description(text)
    if report_date(desc.title) != day:
        raise ValueError("Unexpected report date")
    main, watch = listings(*split_report(raw, league))
    daily = combine(references(main, watch, index))
    if not any(r["high"] for r in daily):
        raise ValueError("No high-value items")
    folder = site / "poe2" / "prices"
    archive = folder / slug
    if any(p.is_symlink() for p in (site / "poe2", folder, archive)):
        raise ValueError("Invalid site layout")
    stamp = day.isoformat()
    batches = {
        p.stem: checked(json.loads(p.read_bytes()))
        for p in archive.glob("????-??-??.json")
    }
    for key in batches:
        if (
            date.fromisoformat(key).isoformat() != key
            or not (archive / (key + ".html")).is_file()
        ):
            raise ValueError("Incomplete day archive")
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
    fields = values(text, desc, stamp, league, main, watch)
    nav = '<nav class="sources" aria-label="日档"><a href="../">最新日报与历史日期</a></nav>'
    document = render(fields, nav)
    if stamp != days[-1]:
        latest = (archive / (days[-1] + ".html")).read_text("utf8")
        if nav not in latest:
            raise ValueError("Unknown archive template")
    else:
        latest = document
    links = "".join(f'<a href="{slug}/{d}.html">{d}</a>' for d in reversed(days))
    menus = (
        f'<details class="notes"><summary>历史日报 · {len(days)} 天</summary>'
        f'<nav class="sources" aria-label="日档">{links}<a href="season.json" download>下载赛季资料</a></nav></details>'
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
    version = os.getenv("GITHUB_RUN_ID", "check")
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
        from poe2_pricing.config import Config
        from poe2_pricing.history import watch_index

        cfg = dict(league=Config.league, index=watch_index())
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
    print(encode(publish(args.site, raw, args.day, cfg["league"], cfg["index"])))


if __name__ == "__main__":
    main()
