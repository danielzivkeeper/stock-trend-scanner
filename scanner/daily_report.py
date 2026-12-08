"""Sends the end-of-day report at a fixed local time.

GitHub starts free scheduled jobs late, by a varying amount. So the evening job
scans early (2:30pm Pacific) and then this step holds the report until
`send_at` (6:00pm Pacific by default):
  - job reached this point before 6pm   -> wait, send at 6:00pm sharp
  - reached it between 6pm and `latest` -> send right away (a little late)
  - reached it after `latest`           -> skip today rather than message at 2am

    python -m scanner.daily_report             # wait for config time, then send
    python -m scanner.daily_report --now       # send immediately (manual test)
"""
from __future__ import annotations

import argparse
import os
import time
from datetime import datetime, time as dtime, timedelta
from typing import Tuple


def decide(now_local: datetime, send_at: dtime, latest: dtime, max_wait_hours: float = 5.0) -> Tuple[str, float]:
    """Pure. ("wait", seconds) | ("send", 0) | ("skip", 0) for a naive local datetime.

    A wait longer than max_wait_hours means the job was delayed past midnight
    and is now aiming at TOMORROW's 6pm - skip instead (GitHub caps a job at 6h,
    and waiting would also block the next morning's scan)."""
    target = now_local.replace(hour=send_at.hour, minute=send_at.minute, second=0, microsecond=0)
    cutoff = now_local.replace(hour=latest.hour, minute=latest.minute, second=0, microsecond=0)
    if now_local < target:
        wait = (target - now_local).total_seconds()
        return ("wait", wait) if wait <= max_wait_hours * 3600 else ("skip", 0.0)
    if now_local <= cutoff:
        return "send", 0.0
    return "skip", 0.0


def _local_now(tz: str) -> datetime:
    from zoneinfo import ZoneInfo

    return datetime.now(ZoneInfo(tz)).replace(tzinfo=None)


def main(argv=None) -> int:
    from scanner.run_scan import ROOT, load_json, send_daily_summary
    from scanner.scoring import load_config

    ap = argparse.ArgumentParser()
    ap.add_argument("--now", action="store_true", help="send immediately, ignoring the clock")
    args = ap.parse_args(argv)

    cfg = load_config(os.path.join(ROOT, "config.json"))
    opts = cfg.get("daily_summary", {})
    tz = opts.get("timezone", "America/Los_Angeles")
    send_at = dtime.fromisoformat(opts.get("send_at", "18:00"))
    latest = dtime.fromisoformat(opts.get("latest_send", "23:00"))

    if not args.now:
        action, seconds = decide(_local_now(tz), send_at, latest)
        if action == "skip":
            print(f"[report] too late today (after {latest} {tz}) - skipping rather than messaging at an odd hour")
            return 0
        if action == "wait":
            print(f"[report] waiting {timedelta(seconds=int(seconds))} to send at {send_at} {tz}", flush=True)
            time.sleep(seconds)

    out = os.path.join(ROOT, "docs", "data")
    results = load_json(os.path.join(out, "results.json"), {})
    market_snapshot = load_json(os.path.join(out, "market.json"), {}) or {"status": "unavailable", "drops": []}
    market_snapshot.setdefault("drops", [])
    market_snapshot.setdefault("status", "ok" if market_snapshot.get("market_date") else "unavailable")
    if not results.get("tickers"):
        print("[report] no scan results to report on")
        return 1
    send_daily_summary(cfg, results["tickers"], out, float(cfg["alert_threshold"]), market_snapshot)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
