import unittest

from arena import state_b as sb

HOUR = 3600


def make_bars(n=200, start=0, price=100.0, step=0.1):
    bars = {}
    for i in range(n):
        p = price + step * i
        bars[start + i * HOUR] = {"open": p, "high": p + 0.5, "low": p - 0.5, "close": p + 0.1, "volume": 1.0}
    return bars


class StateBTests(unittest.TestCase):
    def test_variants_known_and_a_is_plain(self):
        self.assertEqual(sb.VARIANTS["A"], [])
        self.assertEqual(sb.build_variant("A", "base"), "base")

    def test_derivatives_uses_only_closed_hours(self):
        ts = 100 * HOUR
        feats = {str((ts - HOUR) * 1000): {"funding_rate": 0.0001, "basis": -0.0005, "oi_value": 110.0,
                                         "liq_long_usd": 5000.0, "liq_short_usd": 1000.0},
                 str((ts - 2 * HOUR) * 1000): {"oi_value": 100.0},
                 str((ts - 25 * HOUR) * 1000): {"oi_value": 50.0},
                 str(ts * 1000): {"funding_rate": 9.0, "oi_value": 1.0}}  # the hour that is still open must not leak
        text = sb.derivatives_text(feats, ts)
        self.assertIn("funding +0.0100 percent", text)
        self.assertIn("open interest 1-hour +10.00 percent", text)
        self.assertIn("24-hour +120.00 percent", text)
        self.assertNotIn("9.0", text)

    def test_derivatives_empty_when_no_data(self):
        self.assertEqual(sb.derivatives_text({}, 100 * HOUR), "")

    def test_smart_money_texts_are_causal(self):
        bars = make_bars()
        ts = 150 * HOUR
        before = sb.smart_money_2_text(bars, ts) + sb.smart_money_3_text(bars, ts)
        bars[ts] = {"open": 1e6, "high": 2e6, "low": 1.0, "close": 1.5e6, "volume": 1.0}  # open hour, must be ignored
        self.assertEqual(before, sb.smart_money_2_text(bars, ts) + sb.smart_money_3_text(bars, ts))

    def test_gap_detection(self):
        up = [{"open": 1, "high": 1.1, "low": 0.9, "close": 1.05}, {"open": 1.05, "high": 1.5, "low": 1.05, "close": 1.4},
              {"open": 1.4, "high": 1.6, "low": 1.3, "close": 1.5}]
        self.assertIn("bullish gap", sb._fvg(up))
        self.assertEqual(sb._fvg(up[:2] + [{"open": 1, "high": 1.2, "low": 0.5, "close": 1.0}]), "no open gap")

    def test_panel_uses_details_not_names(self):
        det = [{"status": "ok", "state": "confirmed", "strategy_id": "STR-07", "detail": "Phase 2 growth"},
               {"status": "ok", "state": "inactive", "strategy_id": "CP-02", "detail": None},
               {"status": "missing_data", "state": None, "strategy_id": "CP-10", "detail": None}]
        text = sb.panel_text(det)
        self.assertIn("1 of 2 rules active", text)
        self.assertIn("Phase 2 growth", text)
        self.assertNotIn("STR-07", text)


if __name__ == "__main__":
    unittest.main()
