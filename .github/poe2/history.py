"""A daily report contributes acquisition notes and watch candidates only."""

from datetime import date
from html.parser import HTMLParser
import json
import re


class Embedded(HTMLParser):
    def __init__(self):
        super().__init__()
        self.parts = []
        self.active = False
        self.count = 0

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if (
            tag == "script"
            and a.get("type") == "application/json"
            and a.get("id") == "data"
        ):
            self.count += 1
            self.active = True

    def handle_endtag(self, tag):
        if tag == "script":
            self.active = False

    def handle_data(self, data):
        if self.active:
            self.parts.append(data)


def split_report(raw, league):
    text = raw.decode("utf-8-sig")
    if not re.search(r"(?:^|>)\s*" + re.escape(league) + r"\s*<", text):
        raise ValueError("日报与市场不符")
    parser = Embedded()
    parser.feed(text)
    parser.close()
    if parser.count != 1 or parser.active:
        raise ValueError("需要含 data JSON 的日报")
    main, watch = json.loads("".join(parser.parts))
    if not isinstance(main, list) or not main or not isinstance(watch, list):
        raise ValueError("空日报")
    return main, watch


def watch_index():
    """Resolve only unambiguous names. The publisher needs no local client."""
    from .items import catalog

    cat = catalog()
    bases = {}
    for name, base in cat.bases:
        bases.setdefault(name, set()).add(base)
    matches = dict.fromkeys(cat.zh.keys() - bases.keys(), "")
    matches.update({k: next(iter(v)) for k, v in bases.items() if len(v) == 1})
    return matches


def references(main, watch, index):
    notes = []
    for row in main:
        if not row["en"]:
            raise ValueError("日报物品名缺失")
        base = row["base"] if row["cat"] == "传奇" else ""
        if base in ("—", "-"):
            continue
        notes.append(
            dict(
                name=row["en"],
                base=base,
                method=row.get("method") or row.get("got", ""),
                high=True,
            )
        )
    for row in watch:
        name = row[0]
        if name in index:
            notes.append(dict(name=name, base=index[name], high=False, method=""))
    return combine(checked(notes))


def report(raw, config):
    if not config.official:
        raise ValueError("日报与市场不符")
    return references(*split_report(raw, config.league), watch_index())


def checked(rows):
    if not isinstance(rows, list) or not rows:
        raise ValueError("资料为空")
    for r in rows:
        if (
            not isinstance(r, dict)
            or set(r) != {"name", "base", "method", "high"}
            or type(r["high"]) is not bool
            or not all(
                isinstance(r[k], str) and len(r[k]) <= 512
                for k in ("name", "base", "method")
            )
            or not r["name"].strip()
        ):
            raise ValueError("资料结构错误")
    return rows


def _canonical(row):
    # Older HTML included state labels in the English base, and repeated
    # the gem base after "/" in the name. Keep actual base tiers distinct.
    base = re.sub(r"(?: \((?:Corrupted|Mirrored)\))+$", "", row["base"])
    name = row["name"]
    if base and name.endswith("/" + base) and len(name) > len(base) + 1:
        name = name.removesuffix("/" + base)
    if base != row["base"] or name != row["name"]:
        return dict(row, name=name, base=base)
    return row


def combine(*groups):
    out = {}
    for rows in groups:
        for row in rows:
            r = _canonical(row)
            k = r["name"], r["base"]
            old = out.get(k)
            if old and old["high"] and not r["high"]:
                continue
            if old and old["method"] and (not r["method"] or "待核" in r["method"]):
                r = dict(r, method=old["method"])
            out[k] = r
    return [out[k] for k in sorted(out)]


def read_season(data, config):
    if (
        not isinstance(data, dict)
        or data.get("version") != 1
        or data.get("scope") != config.scope
    ):
        raise ValueError("历史包与当前市场不符")
    days = data.get("days")
    if (
        not isinstance(days, list)
        or not days
        or not all(
            isinstance(day, str) and date.fromisoformat(day).isoformat() == day
            for day in days
        )
        or days != sorted(set(days))
    ):
        raise ValueError("日档日期异常")
    rows = checked(data.get("items"))
    if not any(r["high"] for r in rows):
        raise ValueError("日档缺少主表")
    return combine(rows)
