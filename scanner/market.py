"""Daily market check: S&P 500 stocks that fell a lot in one day, plus the
daily summary text.

WHAT A BIG ONE-DAY DROP MEANS (evidence is mixed - this is a "look closer"
list, not a buy list):
  - Short-term reversal: on average, big losers bounce a little over the next
    week or so (Lehmann 1990; Jegadeesh 1990), partly because forced selling
    overshoots.
  - BUT drops caused by real news (earnings misses, guidance cuts, fraud,
    lawsuits) tend to KEEP drifting down (Chan 2003; the flip side of the
    earnings-drift signal). Always check WHY it fell before treating it as a
    bargain.

DATA: constituents from Wikipedia's "List of S&P 500 companies" table (cached
weekly); prices from Yahoo via yfinance in one bulk download (~40 seconds).
"""
from __future__ import annotations

import os
import statistics
from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional, Tuple

SP500_URL = "https://en.wikipedia.org/wiki/List_of_S%26P_500_companies"
UA = "StockTrendScanner/1.0 (https://github.com/danielzivkeeper/stock-trend-scanner)"
SMS_LIMIT = 160


# ------------------------------------------------------------ pure helpers

def find_moves(closes: Dict[str, List[Tuple[str, float]]], names: Optional[Dict[str, str]] = None,
               sectors: Optional[Dict[str, str]] = None) -> Tuple[Optional[str], List[Dict[str, Any]]]:
    """Pure. closes = {ticker: [(YYYY-MM-DD, close), ...] ascending}.

    Returns (latest trading date, every stock's one-day move, worst first). Only
    tickers whose last bar is on that latest date count, so a stale/halted
    stock can't show an old move as "today".
    """
    names, sectors = names or {}, sectors or {}
    latest = max((s[-1][0] for s in closes.values() if len(s) >= 2), default=None)
    if latest is None:
        return None, []
    moves = []
    for t, s in closes.items():
        if len(s) < 2 or s[-1][0] != latest or not s[-2][1]:
            continue
        pct = round((s[-1][1] / s[-2][1] - 1) * 100, 6)  # rounding: 45/50 is -9.9999999...% in floating point
        moves.append({"ticker": t, "name": names.get(t, t), "sector": sectors.get(t, ""), "pct": pct,
                      "close": round(s[-1][1], 2), "prev_close": round(s[-2][1], 2)})
    moves.sort(key=lambda m: m["pct"])
    return latest, moves


def find_drops(closes: Dict[str, List[Tuple[str, float]]], threshold_pct: float,
               names: Optional[Dict[str, str]] = None) -> Tuple[Optional[str], List[Dict[str, Any]]]:
    """Pure. Stocks that fell threshold_pct or more on the latest day, worst first."""
    latest, moves = find_moves(closes, names)
    return latest, [dict(m, pct=round(m["pct"], 2)) for m in moves if m["pct"] <= -abs(threshold_pct)]


def top_movers(moves: List[Dict[str, Any]], n: int) -> Dict[str, List[Dict[str, Any]]]:
    """Pure. moves sorted worst-first -> n biggest gainers and n biggest losers."""
    rounded = [dict(m, pct=round(m["pct"], 2)) for m in moves]
    return {"gainers": [m for m in reversed(rounded) if m["pct"] > 0][:n],
            "losers": [m for m in rounded if m["pct"] < 0][:n]}


def pack_texts(lines: List[str], limit: int = SMS_LIMIT, max_texts: int = 3) -> List[str]:
    """Pure. Greedily packs lines into as few <=limit-char texts as possible."""
    texts: List[str] = []
    cur = ""
    for line in lines:
        line = line if len(line) <= limit else line[:limit - 1] + "…"
        candidate = f"{cur}\n{line}" if cur else line
        if len(candidate) <= limit:
            cur = candidate
        else:
            texts.append(cur)
            cur = line
    if cur:
        texts.append(cur)
    if len(texts) > max_texts:
        texts = texts[:max_texts]
        texts[-1] = texts[-1][:limit - 12] + "\n(more: app)"
    return texts


def next_trading_days(day: str, n: int) -> List[str]:
    """Pure. The next n weekdays after `day` (market holidays are not skipped)."""
    d = date.fromisoformat(day)
    out: List[str] = []
    while len(out) < n:
        d += timedelta(days=1)
        if d.weekday() < 5:
            out.append(d.isoformat())
    return out


def upcoming_earnings(report_dates: Dict[str, List[str]], tickers: List[str], day: str,
                      n_days: int) -> List[Tuple[str, str]]:
    """Pure. [(ticker, YYYY-MM-DD)] for tickers reporting in the next n trading days, soonest first."""
    window = set(next_trading_days(day, n_days))
    hits = []
    for t in dict.fromkeys(tickers):  # keep order, drop duplicates
        soon = sorted(d for d in report_dates.get(t, []) if d in window)
        if soon:
            hits.append((t, soon[0]))
    return sorted(hits, key=lambda x: (x[1], x[0]))


def compose_summary(day: str, market_date: Optional[str], drops: List[Dict[str, Any]], threshold_pct: float,
                    tickers: List[Dict[str, Any]], alert_threshold: float, rising: List[str],
                    dashboard_url: str = "", watch_threshold: Optional[float] = None,
                    earnings_soon: Optional[List[Tuple[str, str]]] = None, earnings_days: int = 2) -> List[str]:
    """Pure. Builds the daily summary as a list of SMS-sized texts."""
    d = datetime.strptime(day, "%Y-%m-%d")
    lines = [f"Daily scan {d.month}/{d.day}"]
    if market_date and market_date != day:
        lines.append(f"Market closed today (last prices {market_date}).")
    elif drops:
        shown = ", ".join(f"{x['ticker']} {x['pct']:.1f}%" for x in drops[:8])
        more = f" +{len(drops) - 8} more" if len(drops) > 8 else ""
        lines.append(f"S&P500 down {threshold_pct:g}%+: {shown}{more}")
    else:
        lines.append(f"No S&P500 stock fell {threshold_pct:g}%+ today.")
    if earnings_soon:
        wd = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
        shown = ", ".join(f"{t} {wd[date.fromisoformat(d).weekday()]}" for t, d in earnings_soon[:8])
        more = f" +{len(earnings_soon) - 8} more" if len(earnings_soon) > 8 else ""
        lines.append(f"\u26a0\ufe0f Earnings next {earnings_days} trading days: {shown}{more}")
    alerts = [t for t in tickers if t["score"] >= alert_threshold]
    if alerts:
        lines.append("ALERTS: " + ", ".join(f"{t['ticker']} {t['score']:.1f}" for t in alerts))
    if watch_threshold is not None:
        watch = sorted((t for t in tickers if watch_threshold <= t["score"] < alert_threshold), key=lambda t: -t["score"])
        if watch:
            more = f" +{len(watch) - 5}" if len(watch) > 5 else ""
            lines.append("Watch: " + ", ".join(f"{t['ticker']} {t['score']:.1f}" for t in watch[:5]) + more)
    top = sorted(tickers, key=lambda t: -t["score"])[:3]
    if top:
        lines.append("Top scores: " + ", ".join(f"{t['ticker']} {t['score']:.1f}" for t in top))
    lines.append("Trending up: " + (", ".join(rising[:5]) if rising else "none"))
    texts = pack_texts(lines)
    # Add the link only where it fits - never spend a whole extra text on it.
    if dashboard_url and len(texts[-1]) + 1 + len(dashboard_url) <= SMS_LIMIT:
        texts[-1] += "\n" + dashboard_url
    return texts


# ------------------------------------------------------------ network

def _fetch_constituents() -> Dict[str, Dict[str, str]]:
    import requests
    from lxml import html as lh
    from urllib.parse import unquote

    doc = lh.fromstring(requests.get(SP500_URL, headers={"User-Agent": UA}, timeout=30).text)
    out = {}
    for tr in doc.xpath('//table[@id="constituents"]/tbody/tr'):
        tds = tr.xpath("./td")
        if len(tds) < 3:
            continue  # header row
        sym = tds[0].text_content().strip().replace(".", "-")
        links = tds[1].xpath(".//a/@href")
        wiki = unquote(links[0].split("/wiki/")[-1]) if links and "/wiki/" in links[0] else ""
        out[sym] = {"name": tds[1].text_content().strip(), "sector": tds[2].text_content().strip(), "wiki": wiki}
    if len(out) < 450:  # sanity check: page layout changed
        raise ValueError(f"only {len(out)} rows parsed")
    return out


def load_constituents(cache_path: str, max_age_days: int = 7) -> Dict[str, Dict[str, str]]:
    """{ticker: {name, sector, wiki}}. Refreshes the cached copy from Wikipedia weekly."""
    from scanner.run_scan import load_json, save_json

    cached = load_json(cache_path, {})
    fresh = cached.get("fetched") and (date.today() - date.fromisoformat(cached["fetched"])).days < max_age_days
    if fresh and isinstance(cached.get("stocks"), dict) and cached["stocks"]:
        return cached["stocks"]
    try:
        stocks = _fetch_constituents()
        save_json(cache_path, {"fetched": date.today().isoformat(), "stocks": stocks})
        return stocks
    except Exception as e:  # noqa: BLE001 - fall back to the last good list
        print(f"[market] S&P 500 list refresh failed ({e}); using cached copy")
        return cached.get("stocks") or {}


def load_sp500(cache_path: str, max_age_days: int = 7) -> Tuple[Dict[str, str], Dict[str, str]]:
    """({ticker: company name}, {ticker: sector})."""
    stocks = load_constituents(cache_path, max_age_days)
    return {t: v["name"] for t, v in stocks.items()}, {t: v["sector"] for t, v in stocks.items()}


def fetch_closes(tickers: List[str]) -> Dict[str, List[Tuple[str, float]]]:
    """One bulk download of ~1 year of daily bars (kept in scanner.prices for chart patterns)."""
    from scanner import prices

    bars = prices.bulk_load(tickers, period="1y")
    return {t: [(b["date"], b["close"]) for b in bs] for t, bs in bars.items()}


def daily_market(data_dir: str, threshold_pct: float, top_n: int = 10) -> Dict[str, Any]:
    """Every scan: one bulk download of all S&P 500 closes -> big drops + top movers."""
    names, sectors = load_sp500(os.path.join(data_dir, "sp500_constituents.json"))
    if not names:
        return {"status": "unavailable", "market_date": None, "drops": [], "gainers": [], "losers": [],
                "threshold_pct": threshold_pct}
    closes = fetch_closes(sorted(names))
    market_date, moves = find_moves(closes, names, sectors)
    drops = [dict(m, pct=round(m["pct"], 2)) for m in moves if m["pct"] <= -abs(threshold_pct)]
    movers = top_movers(moves, top_n)
    up = sum(1 for m in moves if m["pct"] > 0)
    print(f"[market] {len(moves)} S&P 500 stocks, prices as of {market_date}: {up} up, {len(moves) - up} down; "
          f"{len(drops)} fell {threshold_pct:g}%+ ({', '.join(d['ticker'] for d in drops) or 'none'})")
    return {"status": "ok", "market_date": market_date, "drops": drops, "threshold_pct": threshold_pct,
            "checked": len(moves), "advancers": up, "decliners": len(moves) - up,
            "median_pct": round(statistics.median(m["pct"] for m in moves), 2) if moves else None,
            **movers, "as_of": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "_last_close": {t: round(c[-1][1], 4) for t, c in closes.items() if c}}  # not saved; used by the scan


def new_york_today() -> str:
    """Calendar date in New York (DST-aware), so an evening run labels the right trading day."""
    try:
        from zoneinfo import ZoneInfo
        return datetime.now(ZoneInfo("America/New_York")).date().isoformat()
    except Exception:  # noqa: BLE001 - no tz database: approximate with UTC-5
        return (datetime.now(timezone.utc) - timedelta(hours=5)).date().isoformat()
