"""Alert delivery. Every channel is optional and configured by environment
variables (GitHub Actions secrets); a missing or failing channel is logged and
skipped - it never crashes the scan.

Channels:
  - Email (default): sent from SMTP_EMAIL (a Gmail + app password) to
    ALERT_EMAIL, or back to SMTP_EMAIL itself. Turn on Gmail app notifications
    to get a phone alert.
  - Telegram (recommended for instant phone pushes): TELEGRAM_BOT_TOKEN +
    TELEGRAM_CHAT_ID. Free and reliable on iPhone and Android.
  - Carrier email-to-SMS: ALERT_PHONE + ALERT_CARRIER_GATEWAY. Legacy - AT&T
    (2025) and Verizon (vtext/vzwpix, Nov 2026) have shut their gateways down,
    so this only still works on some smaller carriers.
  - ntfy.sh push: NTFY_TOPIC.
"""
from __future__ import annotations

import os
import smtplib
from email.message import EmailMessage
from typing import Any, Dict, List, Optional

SMS_LIMIT = 160  # one SMS segment; gateways truncate or split anything longer


def build_sms(alerts: List[Dict[str, Any]], dashboard_url: str = "") -> str:
    """One compact text covering every alerting ticker, highest score first."""
    if not alerts:
        return ""
    parts = []
    for a in sorted(alerts, key=lambda a: -a["score"]):
        fired = "+".join(_short(s["name"]) for s in a["signals"] if s["triggered"])
        parts.append(f"{a['ticker']} {a['score']:.1f} ({fired})")
    msg = "Scanner: " + "; ".join(parts)
    if dashboard_url and len(msg) + len(dashboard_url) + 1 <= SMS_LIMIT:
        msg += " " + dashboard_url
    if len(msg) > SMS_LIMIT:
        msg = msg[:SMS_LIMIT - 1] + "…"
    return msg


def _short(name: str) -> str:
    return {"earnings_drift": "EPS", "insider_buying": "insiders", "short_squeeze_setup": "short",
            "congressional_trades": "congress", "social_spike": "social", "chart_patterns": "chart"}.get(name, name)


def _smtp_send(to: str, subject: str, body: str) -> bool:
    sender = os.environ.get("SMTP_EMAIL", "").strip()
    password = os.environ.get("SMTP_APP_PASSWORD", "").replace(" ", "").strip()
    if not sender or not password:
        return False
    msg = EmailMessage()
    msg["From"] = sender
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content(body)
    with smtplib.SMTP_SSL(os.environ.get("SMTP_HOST", "smtp.gmail.com"), 465, timeout=30) as s:
        s.login(sender, password)
        s.send_message(msg)
    return True


def send_email(subject: str, body: str) -> bool:
    to = (os.environ.get("ALERT_EMAIL") or os.environ.get("SMTP_EMAIL") or "").strip()
    if not to or not os.environ.get("SMTP_APP_PASSWORD"):
        print("[alerts] email skipped - SMTP_EMAIL / SMTP_APP_PASSWORD not set")
        return False
    try:
        ok = _smtp_send(to, subject, body)
        print("[alerts] email sent" if ok else "[alerts] email skipped")
        return ok
    except Exception as e:  # noqa: BLE001 - log, never crash the scan
        print(f"[alerts] email failed: {type(e).__name__}: {e}")
        return False


def send_sms(text: str) -> bool:
    phone = "".join(ch for ch in os.environ.get("ALERT_PHONE", "") if ch.isdigit())
    gateway = os.environ.get("ALERT_CARRIER_GATEWAY", "").strip().lstrip("@")
    if not phone or not gateway:
        return False  # not configured (the normal case now that big carriers closed their gateways)
    try:
        ok = _smtp_send(f"{phone}@{gateway}", "", text)  # subjects show up as clutter on phones
        print(f"[alerts] SMS sent to ***{phone[-4:]}@{gateway}" if ok else "[alerts] SMS skipped - no SMTP login")
        return ok
    except Exception as e:  # noqa: BLE001
        print(f"[alerts] SMS failed: {type(e).__name__}: {e}")
        return False


def send_telegram(text: str) -> bool:
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat:
        return False
    try:
        import requests

        r = requests.post(f"https://api.telegram.org/bot{token}/sendMessage", timeout=20,
                          json={"chat_id": chat, "text": text, "disable_web_page_preview": True})
        r.raise_for_status()
        print("[alerts] telegram sent")
        return True
    except Exception as e:  # noqa: BLE001 - never print the token
        print(f"[alerts] telegram failed: {type(e).__name__}")
        return False


def send_ntfy(text: str) -> bool:
    topic = os.environ.get("NTFY_TOPIC", "").strip()
    if not topic:
        return False
    try:
        import requests

        requests.post(f"https://ntfy.sh/{topic}", data=text.encode("utf-8"),
                      headers={"Title": "Stock scanner alert"}, timeout=20).raise_for_status()
        print("[alerts] ntfy push sent")
        return True
    except Exception as e:  # noqa: BLE001
        print(f"[alerts] ntfy failed: {type(e).__name__}: {e}")
        return False


def channels_enabled() -> Dict[str, bool]:
    """On/off switches from config.json -> "alerts" (all on if missing)."""
    import json

    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "config.json")
    try:
        with open(path, encoding="utf-8") as f:
            cfg = json.load(f).get("alerts", {})
    except (OSError, ValueError):
        cfg = {}
    return {k: bool(cfg.get(k, True)) for k in ("telegram", "email", "sms", "ntfy")}


def deliver(subject: str, text: str, sms_parts: Optional[List[str]] = None) -> bool:
    """Send one message through every configured + enabled channel. True if any succeeded."""
    import time

    on = channels_enabled()
    results = []
    if on["telegram"]:
        results.append(send_telegram(text))
    if on["email"]:
        results.append(send_email(subject, text))
    if on["sms"]:
        for i, part in enumerate(sms_parts or [text]):
            results.append(send_sms(part))
            if sms_parts and i < len(sms_parts) - 1:
                time.sleep(3)  # helps the carrier deliver multi-part texts in order
    if on["ntfy"]:
        results.append(send_ntfy(text))
    if not any(results):
        print("[alerts] WARNING: no alert channel delivered this message")
    return any(results)


def notify(alerts: List[Dict[str, Any]], dashboard_url: str = "") -> bool:
    text = build_sms(alerts, dashboard_url)
    if not text:
        return False
    print(f"[alerts] message: {text}")
    top = max(alerts, key=lambda a: a["score"])
    subject = f"Stock alert: {top['ticker']} {top['score']:.1f}" + (f" +{len(alerts) - 1} more" if len(alerts) > 1 else "")
    return deliver(subject, text)


def should_alert(ticker: str, score: float, today_iso: str, state: Dict[str, Any],
                 cooldown_days: int, rearm_delta: float = 1.0) -> bool:
    """Don't re-text the same ticker twice a day for a week. Re-alert after the
    cooldown, or sooner if the score jumped by `rearm_delta` or more."""
    from datetime import date

    prev = state.get(ticker)
    if not prev:
        return True
    days = (date.fromisoformat(today_iso) - date.fromisoformat(prev["date"])).days
    return days >= cooldown_days or score >= prev["score"] + rearm_delta


if __name__ == "__main__":
    # python -m scanner.alerts  -> sends one test message through every configured channel
    import sys

    if "--sample" in sys.argv:
        # Exactly what a real alert looks like, built by the real formatter, with made-up numbers.
        fake = {"ticker": "CELH", "score": 6.4,
                "signals": [{"name": "earnings_drift", "triggered": True},
                            {"name": "insider_buying", "triggered": True},
                            {"name": "social_spike", "triggered": False}]}
        msg = "PRACTICE (not real) " + build_sms([fake], "https://danielzivkeeper.github.io/stock-trend-scanner/")
    else:
        msg = "Test from your stock scanner - alerts are working. Real ones look like: HIMS 6.1 (EPS+insiders)"
    ok = deliver("Stock scanner test" if "--sample" not in sys.argv else "PRACTICE stock alert", msg)
    print(f"[alerts] test result: {'delivered' if ok else 'NOT delivered on any channel'}")
    sys.exit(0 if ok else 1)
