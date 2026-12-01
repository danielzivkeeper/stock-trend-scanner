"""Offline tests for the S&P 500 big-drop finder and the daily summary text."""
import unittest

from scanner.market import (SMS_LIMIT, compose_summary, find_drops, find_moves, next_trading_days, pack_texts,
                            top_movers, upcoming_earnings)


def series(*closes, last="2026-10-12"):
    days = ["2026-10-08", "2026-10-09", last][-len(closes):]
    return list(zip(days, closes))


class Drops(unittest.TestCase):
    def test_finds_drops_at_or_beyond_threshold_worst_first(self):
        closes = {"AAA": series(100, 89.0),     # -11%
                  "BBB": series(50, 45.0),      # -10% exactly -> included
                  "CCC": series(20, 18.2),      # -9%
                  "DDD": series(10, 7.0),       # -30%
                  "UPP": series(10, 12.0)}
        day, drops = find_drops(closes, 10, {"AAA": "Alpha"})
        self.assertEqual(day, "2026-10-12")
        self.assertEqual([d["ticker"] for d in drops], ["DDD", "AAA", "BBB"])
        self.assertEqual(drops[1]["name"], "Alpha")
        self.assertAlmostEqual(drops[1]["pct"], -11.0)

    def test_stale_ticker_cannot_report_old_move_as_today(self):
        closes = {"AAA": series(100, 101.0), "HALT": series(100, 50.0, last="2026-10-09")}
        _, drops = find_drops(closes, 10)
        self.assertEqual(drops, [])

    def test_empty(self):
        self.assertEqual(find_drops({}, 10), (None, []))


class Movers(unittest.TestCase):
    def test_top_gainers_and_losers(self):
        closes = {"UP1": series(100, 120.0), "UP2": series(100, 105.0), "FLAT": series(100, 100.0),
                  "DN1": series(100, 97.0), "DN2": series(100, 80.0), "OLD": series(100, 300.0, last="2026-10-09")}
        day, moves = find_moves(closes, {"UP1": "Up One"}, {"UP1": "Tech"})
        m = top_movers(moves, 1)
        self.assertEqual(day, "2026-10-12")
        self.assertEqual([x["ticker"] for x in m["gainers"]], ["UP1"])
        self.assertEqual((m["gainers"][0]["name"], m["gainers"][0]["sector"], m["gainers"][0]["pct"]),
                         ("Up One", "Tech", 20.0))
        self.assertEqual([x["ticker"] for x in m["losers"]], ["DN2"])
        all_m = top_movers(moves, 10)
        self.assertEqual([x["ticker"] for x in all_m["gainers"]], ["UP1", "UP2"])  # flat is neither
        self.assertEqual([x["ticker"] for x in all_m["losers"]], ["DN2", "DN1"])


class EarningsWarning(unittest.TestCase):
    def test_next_trading_days_skip_weekends(self):
        self.assertEqual(next_trading_days("2026-11-27", 2), ["2026-11-30", "2026-12-01"])  # Fri -> Mon, Tue

    def test_only_reports_in_window_soonest_first(self):
        dates = {"AAA": ["2026-08-01", "2026-12-01"],   # Tue - in window
                 "BBB": ["2026-11-30"],                 # Mon - in window
                 "CCC": ["2026-12-02"],                 # Wed - outside 2 trading days
                 "DDD": ["2026-11-27"]}                 # today - already happened / tonight, not counted
        got = upcoming_earnings(dates, ["AAA", "BBB", "CCC", "DDD", "AAA"], "2026-11-27", 2)
        self.assertEqual(got, [("BBB", "2026-11-30"), ("AAA", "2026-12-01")])

    def test_summary_line(self):
        t = "\n".join(compose_summary("2026-11-27", "2026-11-27", [], 10, [], 5.0, [],
                                      earnings_soon=[("BBB", "2026-11-30"), ("AAA", "2026-12-01")]))
        self.assertIn("Earnings next 2 trading days: BBB Mon, AAA Tue", t)
        self.assertNotIn("Earnings", "\n".join(compose_summary("2026-11-27", "2026-11-27", [], 10, [], 5.0, [])))


class Packing(unittest.TestCase):
    def test_packs_lines_into_sms_sized_texts(self):
        texts = pack_texts(["a" * 100, "b" * 50, "c" * 100])
        self.assertEqual(len(texts), 2)
        self.assertTrue(all(len(t) <= SMS_LIMIT for t in texts))
        self.assertEqual(texts[0], "a" * 100 + "\n" + "b" * 50)

    def test_caps_number_of_texts(self):
        texts = pack_texts(["x" * 150] * 6, max_texts=3)
        self.assertEqual(len(texts), 3)
        self.assertTrue(texts[-1].endswith("(more: app)"))
        self.assertTrue(all(len(t) <= SMS_LIMIT for t in texts))


class Summary(unittest.TestCase):
    TICKERS = [{"ticker": "HIMS", "score": 1.2}, {"ticker": "CELH", "score": 6.0}, {"ticker": "PTON", "score": 0.9},
               {"ticker": "ELF", "score": 0.0}]

    def text(self, **kw):
        args = dict(day="2026-10-12", market_date="2026-10-12", drops=[], threshold_pct=10,
                    tickers=self.TICKERS, alert_threshold=5.0, rising=[], dashboard_url="")
        args.update(kw)
        return "\n".join(compose_summary(**args))

    def test_drops_first_then_alerts_scores_trending(self):
        drops = [{"ticker": "XYZ", "pct": -14.25}, {"ticker": "ABC", "pct": -10.0}]
        t = self.text(drops=drops, rising=["DECK"])
        lines = t.split("\n")
        self.assertEqual(lines[0], "Daily scan 10/12")
        self.assertEqual(lines[1], "S&P500 down 10%+: XYZ -14.2%, ABC -10.0%")
        self.assertIn("ALERTS: CELH 6.0", t)
        self.assertIn("Top scores: CELH 6.0, HIMS 1.2, PTON 0.9", t)
        self.assertIn("Trending up: DECK", t)

    def test_watch_tier_line(self):
        t = self.text(watch_threshold=1.0)
        self.assertIn("Watch: HIMS 1.2", t)
        self.assertNotIn("Watch: CELH", t)  # CELH is an alert, not a watch

    def test_quiet_day(self):
        t = self.text()
        self.assertIn("No S&P500 stock fell 10%+ today.", t)
        self.assertNotIn("ALERTS", self.text(tickers=self.TICKERS[:1]))

    def test_link_only_added_when_it_fits(self):
        short = compose_summary("2026-10-12", "2026-10-12", [], 10, [], 5.0, [], "https://x.io/s/")
        self.assertEqual(len(short), 1)
        self.assertTrue(short[0].endswith("https://x.io/s/"))
        long_url = "https://" + "y" * 140
        self.assertEqual(len(compose_summary("2026-10-12", "2026-10-12", [], 10, [], 5.0, [], long_url)), 1)

    def test_holiday_says_market_closed(self):
        self.assertIn("Market closed today (last prices 2026-10-09)", self.text(market_date="2026-10-09"))

    def test_many_drops_are_trimmed(self):
        drops = [{"ticker": f"T{i}", "pct": -11.0} for i in range(12)]
        self.assertIn("+4 more", self.text(drops=drops))

    def test_every_text_fits_in_one_sms(self):
        drops = [{"ticker": f"LONG{i}", "pct": -12.34} for i in range(8)]
        parts = compose_summary("2026-10-12", "2026-10-12", drops, 10, self.TICKERS, 5.0, ["DECK", "ONON"],
                                "https://danielzivkeeper.github.io/stock-trend-scanner/")
        self.assertTrue(all(len(p) <= SMS_LIMIT for p in parts))
        self.assertLessEqual(len(parts), 3)


if __name__ == "__main__":
    unittest.main()
