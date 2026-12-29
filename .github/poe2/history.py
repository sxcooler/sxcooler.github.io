"""A daily report contributes acquisition notes and watch candidates only."""

from datetime import date
from html.parser import HTMLParser
import json
import re
import math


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
    matches.update({f"{name}/{base}": base for name, base in cat.bases})
    return matches


def placeholder(value):
    return (
        not value
        or value.strip() in ("-", "—", "未知")
        or any(token in value for token in ("待核", "未逐项核实", "未核实", "未确认"))
    )


def observe_row(row, reason):
    return [
        row["en"],
        row.get("e", "—"),
        "—",
        row.get("tm", "—"),
        row.get("detail", "—"),
        reason,
        row.get("priceSource") or reason,
    ]


def curate(main, watch, index, *, current=False):
    """Apply the same admissions check to Drive, local HTML and public archives."""
    accepted = []
    observations = list(watch)
    for original in main:
        row = dict(original)
        name = row["en"].strip()
        price = row.get("e")
        # Early offline fixtures contained acquisition notes without prices.
        if not name or (
            (current or "e" in row)
            and (
                type(price) not in (int, float)
                or not math.isfinite(price)
                or price <= 50
            )
        ):
            raise ValueError("无效日报单价或名称")
        row["en"] = name
        source = row.get("priceSource", "")
        if "poe2filter" in source.lower():
            # Older verified reports did not include a type marker.
            states = re.findall(r"\btype\s*[:=：]\s*([\w.-]+)", source, re.I)
            if "type" in row:
                states.append(str(row["type"]))
            if (
                (current and not states)
                or any(x != "0" for x in states)
                or re.search(r"\b(?:fixed|previous)\b", source, re.I)
            ):
                observations.append(observe_row(row, "PoE2Filter 非当期有效估价"))
                continue
        row["cat"] = row["cat"].strip()
        if row["cat"] == "传奇" and placeholder(row.get("base")):
            base = index.get(name)
            if not base:
                observations.append(observe_row(row, "传奇底材或变体待核"))
                continue
            row["base"] = base
        accepted.append(row)
    return accepted, observations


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
    index = watch_index()
    main, watch = curate(*split_report(raw, config.league), index)
    if not main:
        raise ValueError("日报缺少有效主表")
    return references(main, watch, index)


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


def canonical(row):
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
            r = canonical(row)
            k = r["name"], r["base"]
            old = out.get(k)
            if old and old["high"] and not r["high"]:
                continue
            if old and not placeholder(old["method"]) and placeholder(r["method"]):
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
