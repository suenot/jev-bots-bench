import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import v2  # noqa: E402


class MetricsTest(unittest.TestCase):
    def rows(self):
        return [{"id": f"e{i}", "pair": "BTCUSDT", "asof": f"2025-03-{i + 1:02d}", "up": i % 2, "momentum_7d": 0.1 if i % 2 else -0.1} for i in range(6)]

    def test_perfect_forecaster(self):
        rows = self.rows()
        probs = {r["id"]: 0.9 if r["up"] else 0.1 for r in rows}
        m = v2.metrics_of(rows, probs)
        self.assertEqual(m["accuracy"], 1.0)
        self.assertAlmostEqual(m["brier"], 0.01)

    def test_tie_counts_as_down(self):
        rows = self.rows()
        probs = {r["id"]: 0.5 for r in rows}
        self.assertEqual(v2.metrics_of(rows, probs)["accuracy"], 0.5)

    def test_bootstrap_is_deterministic_and_ordered(self):
        rows = self.rows()
        probs = {r["id"]: 0.9 if r["up"] else 0.1 for r in rows}
        stat = lambda s: v2.metrics_of(s, probs)["accuracy"]
        a = v2.cluster_bootstrap(rows, stat, draws=200)
        self.assertEqual(a, v2.cluster_bootstrap(rows, stat, draws=200))
        self.assertLessEqual(a[0], a[1])

    def test_parse_p_up(self):
        self.assertEqual(v2.parse_p_up('{"p_up": 0.62}'), 0.62)
        self.assertEqual(v2.parse_p_up('{"p_up": 0.5}'), 0.499)
        self.assertEqual(v2.parse_p_up('text {"p_up": 0.99} text'), 0.95)
        self.assertEqual(v2.parse_p_up([{"type": "text", "text": '{"p_up": 0.4}'}]), 0.4)


class BuildTest(unittest.TestCase):
    def test_layers_are_appended_in_order_and_news_may_be_absent(self):
        with tempfile.TemporaryDirectory() as tmp:
            layers = Path(tmp)
            (layers / "candles.jsonl").write_text(json.dumps({"id": "e000001", "text": "C"}) + "\n")
            (layers / "macro.jsonl").write_text(json.dumps({"id": "e000001", "text": "M"}) + "\n")
            old = v2.LAYERS
            v2.LAYERS = layers
            try:
                text = v2.build_inputs("V3")["e000001"]
            finally:
                v2.LAYERS = old
        self.assertLess(text.index("Candles"), text.index("Macro context"))
        self.assertNotIn("Headlines", text)  # no news row: no block, no "not available" noise


if __name__ == "__main__":
    unittest.main()
