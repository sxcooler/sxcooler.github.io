"""Merge public market snapshots while preserving every visible Normal item."""

from collections import defaultdict
from datetime import datetime, timedelta, timezone
from math import isfinite
import re
from statistics import median
from urllib.parse import quote

BEIJING = timezone(timedelta(hours=8))
FILTER = "https://poe2filter.com/tier-list/"
TRADE = "https://www.pathofexile.com/trade2/search/poe2/"
VARIANTS = {"Corrupted": "腐化", "Mirrored": "复制", "Identified": "已鉴定"}
GROUPS = {
    "Currency": "通货",
    "Reforging Currency": "通货",
    "Fluxes": "通货",
    "Coins": "通货",
    "Verisium": "通货",
    "Abyssal Eyes": "深渊之眼",
    "Ancient Augments": "增幅物",
    "Ancient Bones": "古代骨骸",
    "Delirium": "幻雾",
    "Idols": "神像",
    "Map Fragments": "碎片",
    "Fragments": "碎片",
    "Omens": "预兆",
    "Ritual": "预兆",
    "Soul Cores": "魂核",
    "Vaal Theses": "瓦尔论著",
    "Vault Keys": "钥匙",
    "Breach": "裂隙",
    "Alloys": "合金",
    "Essences": "精髓",
    "Ores": "矿石",
    "Tablets": "碑牌",
    "Wombgifts": "胎赐",
    "Expedition": "远征",
    "Incubators": "孵化器",
}
# Ambiguous or absent in the client dictionary. Verified by item and base on PoE2DB.
NAMES = {
    "Goldshaper": "塑金者",
    "Thunderfist": "雷拳",
    "Idle Hands": "遊手好閒",
    "Briarpatch": "薔薇眼罩",
    "Sanguar Oil": "腥紅潤油",
    "Sanguar Resin": "腥紅樹脂",
    "Sanguar Thread": "腥紅絲綢",
    "Anoint in Blood": "鮮血祝聖",
    "The Road Warrior": "無畏戰士",
}
DROPS = {
    "Corrupted Nexus": "腐化枢纽",
    "Ritual Reward": "祭祀奖励",
    "Recipe": "配方合成",
    "Simulacrum": "拟像",
    "Treasures": "宝藏",
    "Possessed Monsters": "被附身的怪物",
    "Atziri's Temple": "阿兹里神殿",
}


def category(group):
    if group.endswith("Runes"):
        return "符文"
    if group.endswith("Gems"):
        return "宝石"
    return GROUPS.get(group, group)


def stamp(at):
    when = datetime.fromtimestamp(at, BEIJING)
    return dict(
        t=when.strftime("%Y%m%d%H%M%S"),
        tm=when.strftime("%m月%d日 %H:%M"),
        detail=when.strftime("北京 %Y年%m月%d日 %H:%M:%S"),
    )


def amounts(ex, divine):
    return f"{ex:,.4f} e" + (f"（{ex / divine:,.2f} d）" if ex >= divine else "")


def append(row, field, note):
    row[field] = "\n".join(filter(None, (row.get(field), note)))


def outlier(q, divine):
    value = q["price"]
    if value >= 100_000 * divine:
        return "报价达到 10 万 d"
    history = [float(s.split("|")[0]) for s in q.get("history", [])]
    samples = [v for v in history if isfinite(v) and v > 0]
    if len(samples) >= 3:
        mid = median(samples)
        if value > 10 * mid and max(samples) > 100 * mid:
            return f"历史中位 {mid:,.2f} e，最高 {max(samples):,.2f} e"
    return ""


def rates(batches):
    result = {
        k: batches["currency"][k + " orb"]["price"]
        for k in ("divine", "exalted", "chaos")
    }
    if result["exalted"] != 1 or not all(
        isfinite(v) and v > 0 for v in result.values()
    ):
        raise ValueError("Invalid unit rates")
    return result


def primary(dom, batches, divine, now):
    rows = []
    seen = set()
    checks = []
    for section in ("uniques", "currency"):
        unique = section == "uniques"
        batch = batches[section]
        for tier, raw, name, label, group, drop in dom[section]:
            base, _, suffix = (
                raw.rstrip(" ↑↓").partition(" (") if unique else ("", "", "")
            )
            base = base.rstrip(" ↑↓")
            variant = VARIANTS.get(suffix.rstrip(")"), suffix.rstrip(")")) or "—"
            identity = (name.casefold(), base.casefold(), variant)
            if not tier or not name or (unique and not base) or identity in seen:
                raise ValueError(f"Invalid Normal item {identity}")
            seen.add(identity)
            row = dict(
                en=name,
                cat="传奇" if unique else category(group),
                base=base or "—",
                tier=tier,
                pos=len(rows),
                v=variant,
                variant=raw if unique else group,
                e=None,
                alias=label if label != name else "",
                url=FILTER + section,
                priceSource="PoE2Filter 未提供可匹配单价",
            )
            rows.append(row)
            if drop:
                origin = drop.removeprefix("Dropped by ").split(" (")[0]
                row.update(got=DROPS.get(origin, origin), method="PoE2Filter · " + drop)
                if origin == "Zarokh, the Temporal":
                    row.update(
                        got="丝克玛试炼 · 扎洛克",
                        method="PoE2Filter 标注为丝克玛试炼首领扎洛克（Zarokh）掉落。",
                    )
            if name == "Temporalis" and base == "Silk Robe":
                row.update(
                    alias="时空衣 時空衣",
                    got="终焉烈焰 · 扎洛克",
                    method="在至少 80 级的丝克玛试炼中使用 The Last Flame 遗物并击败 Zarokh, the Temporal。",
                    url="https://poe2db.tw/us/The_Last_Flame",
                )
            if name == "Thunderstep" and base == "Studded Boots":
                row["baseZh"] = "鉚釘長靴"
            if name == "The Gnashing Sash":
                row["alias"] = "愤恨饰带"
            key = name.casefold()
            q = batch.get(key + "/" + base.casefold()) or batch.get(key)
            if not q and not unique:
                q = batches["items"].get(key)
            if not q or not q.get("price"):
                continue
            when = datetime.fromisoformat(q["ts"]).timestamp()
            source = f"PoE2Filter · type={q.get('type', '未知')}"
            if q.get("type") == 3:
                source += " · 低样本"
            if now.timestamp() - when >= 72 * 3600 and name != "Exalted Orb":
                source += " · 过期（超过 72 小时）"
            reason = outlier(q, divine)
            if reason:
                row.update(
                    priceSource="异常估价，暂无可比价",
                    latest=f"已排除异常 {source} · {amounts(q['price'], divine)} · {stamp(when)['tm']}\n{reason}",
                )
                if base:
                    checks.append((name, base))
            else:
                row.update(e=q["price"], priceSource=source, **stamp(when))
    return rows, checks


def supplements(ninja, offers, fx, league):
    # Keep the sample size for the exact listing group, never pool sockets or corruption.
    groups = defaultdict(list)
    for name, base, corrupted, mirrored, sockets, amount, unit, at in offers:
        if unit in fx and 0 < amount * fx[unit] < 100_000 * fx["divine"]:
            groups[name, base, corrupted, mirrored, sockets].append(
                (amount * fx[unit], at)
            )
    for (name, base, corrupted, mirrored, sockets), sample in groups.items():
        prices, times = zip(*sample)
        yield dict(
            name=name,
            base=base,
            corrupted=corrupted,
            mirrored=mirrored,
            sockets=sockets,
            ex=median(prices),
            at=max(times),
            listings=len(sample),
            url=TRADE + quote(league),
            source="Trade2 最低价页中位数",
        )
    slug = league.lower().replace(" ", "-")
    for q in ninja:
        if not q.get("suspect"):
            yield dict(
                q, source="poe.ninja", url="https://poe.ninja/poe2/economy/" + slug
            )


def merge(rows, quotes, divine):
    by_name = defaultdict(list)
    for r in rows:
        by_name[r["en"].casefold(), r["cat"] == "传奇"].append(r)
    for q in quotes:
        name, base, ex = q["name"], q.get("base", ""), q["ex"]
        if not isfinite(ex) or not 0 < ex < 100_000 * divine:
            continue
        choices = by_name[name.casefold(), bool(base)]
        v = "腐化" if q.get("corrupted") else "复制" if q.get("mirrored") else "—"
        exact = [r for r in choices if r["base"] == (base or "—") and r["v"] == v]
        plain = re.sub("^Rune(mastered|forged) ", "", base)
        related = [r for r in choices if r["base"] == plain]
        source = q["source"]
        count = q.get("listings")
        if count is not None:
            source += f" · {count} 条挂牌" + ("，低样本" if count < 5 else "")
        time = stamp(q["at"])
        note = f"{source} · {amounts(ex, divine)} · {time['tm']}"
        if exact and not q.get("sockets"):
            r = exact[0]
            if r["e"] is None and (count is None or count >= 5):
                r.update(e=ex, priceSource=source, **time)
            else:
                if r["e"]:
                    if max(r["e"], ex) >= 2 * min(r["e"], ex):
                        note += " · 价差达两倍，待核"
                    r["otherE"] = max(r.get("otherE", 0), ex)
                append(r, "latest", note)
        elif related or (
            len(choices) == 1 and base.startswith(("Runemastered ", "Runeforged "))
        ):
            r = (related or choices)[0]
            details = " ".join(
                filter(
                    None,
                    (
                        base,
                        v if v != "—" else "",
                        f"{q['sockets']}孔" if q.get("sockets") else "",
                    ),
                )
            )
            append(r, "variant", details + " · " + note)
        elif ex > 50:
            r = dict(
                en=name,
                cat="传奇" if base else category(q["category"]),
                base=base or "—",
                v=v,
                variant=base,
                e=ex,
                priceSource=source,
                url=q["url"],
                **time,
            )
            rows.append(r)
            choices.append(r)
