import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import news_v3 as n

def minute_rows(start, count, price=100.0):
    return [(start + 60 * i, price + i * 0.01, price + i * 0.01 + 0.02, price + i * 0.01 - 0.02, price + i * 0.01 + 0.005, 1.0) for i in range(count)]

class BarsTest(unittest.TestCase):
    def test_only_complete_bars_before_end(self):
        s = n.Series(minute_rows(0, 600))
        end = 3600 * 5 + 1800  # half way through the 6th hour
        bars = s.bars(3600, end, 4)
        self.assertEqual([b[0] for b in bars], [3600 * 1, 3600 * 2, 3600 * 3, 3600 * 4])
        for b in bars:
            self.assertLessEqual(b[0] + 3600, end)

    def test_gap_bar_is_dropped(self):
        rows = [r for r in minute_rows(0, 300) if not (3600 <= r[0] < 3600 + 1800)]
        bars = n.Series(rows).bars(3600, 3600 * 5, 5)
        self.assertNotIn(3600, [b[0] for b in bars])

    def test_entry_is_first_bar_after_60s(self):
        s = n.Series(minute_rows(0, 100))
        self.assertEqual(s.first_at_or_after(1000 + 60)[0], 1080)

class RenderTest(unittest.TestCase):
    def test_variants_add_layers(self):
        ev = {"coin": "BTC", "source": "X", "headline": "h", "ctext": "C", "mtext": "M"}
        n0, n1, n2 = (n.render(ev, v) for v in ("N0", "N1", "N2"))
        self.assertNotIn("C", n0.split("Headline: h")[1])
        self.assertIn("C", n1); self.assertNotIn("Markets before", n1)
        self.assertIn("Markets before", n2)

if __name__ == "__main__":
    unittest.main()
