import importlib.util
import math
import random
import re
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location("candles", Path(__file__).with_name("candles.py"))
candles = importlib.util.module_from_spec(spec)
spec.loader.exec_module(candles)

H, D = candles.H, candles.D
START = 1_675_209_600  # a UTC midnight, 2023-02-01
DAYS = 320


def synthetic(days=DAYS, seed=7, hole=None):
    rnd = random.Random(seed)
    price, out = 100.0, {}
    for i in range(days * 24):
        t = START + i * H
        o = price
        price *= math.exp(rnd.gauss(0, 0.004))
        hi, lo = max(o, price) * 1.001, min(o, price) * 0.999
        out[t] = (o, hi, lo, price, rnd.uniform(50, 150))
    if hole:
        for t in range(hole[0], hole[1], H):
            out.pop(t, None)
    return out


def mondays(hourly):
    ts = sorted(hourly)
    return [t for t in ts if (t - candles.MONDAY0) % (7 * D) == 0 and t - 62 * D >= ts[0] and t + 30 * D <= ts[-1]]


class CausalityTest(unittest.TestCase):
    def test_future_does_not_change_text(self):
        full = synthetic()
        cands = mondays(full)
        self.assertGreaterEqual(len(cands), 20)
        rnd = random.Random(1)
        for asof in rnd.sample(cands, 20):
            cut = {t: b for t, b in full.items() if t < asof}
            ext = {t: b for t, b in full.items() if t < asof + 30 * D}
            a, _ = candles.build_text(cut, asof)
            b, _ = candles.build_text(ext, asof)
            self.assertIsNotNone(a)
            self.assertEqual(a, b)

    def test_garbage_future_ignored(self):
        full = synthetic()
        asof = mondays(full)[5]
        poisoned = {t: (b if t < asof else (1e9, 1e9, 1e-9, 1e9, 1e12)) for t, b in full.items()}
        self.assertEqual(candles.build_text(full, asof)[0], candles.build_text(poisoned, asof)[0])

    def test_bar_closing_at_asof_not_used_as_open(self):
        # the hour starting at asof closes after asof and must never matter
        full = synthetic()
        asof = mondays(full)[3]
        changed = dict(full)
        changed[asof] = (1, 2, 0.5, 1.5, 5)
        self.assertEqual(candles.build_text(full, asof)[0], candles.build_text(changed, asof)[0])

    def test_gap_handling_still_causal(self):
        full = synthetic()
        asof = mondays(full)[6]
        holey = synthetic(hole=(asof - 5 * D, asof - 4 * D))
        cut = {t: b for t, b in holey.items() if t < asof}
        self.assertEqual(candles.build_text(cut, asof)[0], candles.build_text(holey, asof)[0])


class ContentTest(unittest.TestCase):
    def setUp(self):
        self.full = synthetic()
        self.asof = mondays(self.full)[8]

    def test_blind_and_short(self):
        text, info = candles.build_text(self.full, self.asof)
        self.assertLessEqual(len(text), 1200)
        self.assertNotRegex(text, r"\b(19|20)\d\d\b")
        self.assertNotRegex(text, r"USDT|BTC|ETH|\d{4}-\d{2}")
        self.assertFalse(info["missing"])
        for label in ("4h RSI14: ", "1d RSI14: ", "Returns: ", "Last 4 weekly returns", "Last 6 daily returns", "Last 12 4h returns"):
            self.assertIn(label, text)

    def test_deterministic(self):
        self.assertEqual(candles.build_text(self.full, self.asof), candles.build_text(dict(self.full), self.asof))

    def test_price_scale_invariant(self):
        scaled = {t: tuple(x * 1000 if i < 4 else x for i, x in enumerate(b)) for t, b in self.full.items()}
        self.assertEqual(candles.build_text(self.full, self.asof)[0], candles.build_text(scaled, self.asof)[0])

    def test_return_value(self):
        text, _ = candles.build_text(self.full, self.asof)
        p0, p1 = self.full[self.asof - 25 * H][3], self.full[self.asof - H][3]
        self.assertIn("24h " + candles.pct(p1 / p0 - 1), text)

    def test_short_history_drops_lines_not_row(self):
        short = {t: b for t, b in self.full.items() if self.asof - 35 * D <= t < self.asof}
        text, info = candles.build_text(short, self.asof)
        self.assertIsNotNone(text)
        self.assertFalse(info["missing"])

    def test_no_core_no_row(self):
        short = {t: b for t, b in self.full.items() if self.asof - 10 * D <= t < self.asof}
        self.assertIsNone(candles.build_text(short, self.asof)[0])


class AggregationTest(unittest.TestCase):
    def test_minutes_to_hours(self):
        rows = [(START + i * 60, 1 + i, 2 + i, 0.5, 1.5 + i, 1.0) for i in range(120)]
        rows.append(rows[5])  # duplicate
        rows += [(START + 7200 + i * 60, 1, 1, 1, 1, 1) for i in range(30)]  # incomplete hour
        hours, st = candles.minutes_to_hours(rows)
        self.assertEqual(sorted(hours), [START, START + H])
        self.assertEqual(st["dup"], 1)
        self.assertEqual(st["hours_incomplete"], 1)
        o, h, l, c, v = hours[START]
        self.assertEqual((o, c, v), (1, 60.5, 60.0))
        self.assertEqual(h, 61)

    def test_rsi_extremes(self):
        self.assertEqual(candles.rsi14([float(i) for i in range(30)]), 100.0)
        self.assertAlmostEqual(candles.rsi14([float(-i) for i in range(30)]), 0.0)

    def test_format(self):
        self.assertEqual(candles.pct(0.012345), "+1.23%")
        self.assertEqual(candles.pct(-0.0456), "-4.56%")
        self.assertEqual(candles.pct(0.1234), "+12.3%")
        self.assertEqual(candles.pct(0.0), "+0.00%")


if __name__ == "__main__":
    unittest.main()
