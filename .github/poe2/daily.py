"""Generate today's daily report from public sources, locally or in the Pages checkout."""

import argparse
from datetime import datetime
import json
from pathlib import Path
from urllib.parse import quote

if __package__:
    from . import report, sources
    from tools import poe2_pages as pages
    from tools.prepare_poe2_pages import market_data
else:
    import report
    import sources
    import poe2_pages as pages


def generate(site, cfg, now, fetch=pages.fetch_hour):
    league = cfg["league"]
    dom = sources.normal()
    batches = sources.prices()
    for section, items in dom.items():
        # Detect a truncated tab or a reset to Common. Never prune individual rows.
        if len(items) < 0.85 * len(batches[section]):
            raise ValueError(f"Incomplete Normal tab: {section} ({len(items)})")
    fx = report.rates(batches)
    rows, checks = report.primary(dom, batches, fx["divine"], now)
    count = len(rows)
    ninja, coverage = sources.ninja(league)
    offers, sample = sources.trade(league, checks)
    report.merge(rows, report.supplements(ninja, offers, fx, league), fx["divine"])
    end = int(now.timestamp()) // 3600 * 3600
    volume = pages.liquidity(rows, [], cfg["ids"], end, league, fetch)
    translations = {k.casefold(): v for k, v in (cfg["tw"] | report.NAMES).items()}
    for row in rows:
        name = row["en"]
        row["zh"] = translations.get(name.casefold(), "—")
        row.setdefault("baseZh", translations.get(row.get("base", "").casefold(), "—"))
        # These two gem titles use title case in PoE2DB. Levels are part of the path.
        title = (
            name.title()
            if name in ("Fist of Kalguur", "Fragments of the Past")
            else name
        )
        if row["zh"] != "—":
            row["dbPath"] = quote(title.replace("'", "").replace(" ", "_"), safe="")
    desc = pages.Description("")
    desc.guide = [
        "选“Normal 原序”可按网页分栏浏览，包括同底材低价物品和缺价项。",
        "点击单价可比较来源、时间和不同版本的报价。通货请在游戏内交易，其他物品可点最右侧「搜索」前往官方市集。",
        "按繁中名称打开物品资料。流动性只统计可确认的官方交易所成交。",
    ]
    desc.methods = [
        f"北京 {now:%Y-%m-%d %H:%M} 采集。PoE2Filter League · Normal 共 {count} 项，传奇 Show all {len(dom['uniques'])} 项，通货 All {len(dom['currency'])} 项。另补单件超过 50 e 的 {len(rows) - count} 项。汇率取同批通货。",
        "保留所有 type。网页报价达到 10 万 d，或有至少 3 个历史样本且报价超过中位数 10 倍、最高样本超过中位数 100 倍时，原价仅作异常证据。同款优先取至少 5 条同组即买挂牌的中位数，其次用至少 5 条挂牌的 poe.ninja 估价。无可靠替代时保留缺价。",
        coverage + sample,
        volume,
    ]
    print(*desc.methods, sep="\n")
    return pages.publish_rows(site, now.date(), league, cfg["index"], rows, [], desc)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--site", type=Path, required=True)
    parser.add_argument("--scheduled", action="store_true")
    args = parser.parse_args()
    cfg = (
        market_data()
        if __package__
        else json.loads(Path(__file__).with_name("market.json").read_bytes())
    )
    now = datetime.now(pages.BEIJING)
    slug = cfg["league"].lower().replace(" ", "-")
    dest = args.site / "poe2" / "prices" / slug / f"{now.date()}.html"
    if (
        args.scheduled
        and dest.is_file()
        and dest.read_text("utf8").endswith("<!-- poe2_daily -->")
    ):
        print("Already generated", now.date())
        return
    print(pages.encode(generate(args.site, cfg, now)))


if __name__ == "__main__":
    main()
