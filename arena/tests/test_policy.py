import json
import tempfile
import unittest
from pathlib import Path

from arena.policy import calibrate, decide, load_config, load_margins, margin_for, quantile_margin, slot_usd


class PolicyTests(unittest.TestCase):
    def test_config_is_valid_and_slot_is_equal(self):
        config = load_config()
        self.assertEqual(len(config["pairs"]), 9)
        self.assertAlmostEqual(slot_usd(config) * 9, 100000)

    def test_probability_inside_the_margin_is_flat(self):
        self.assertEqual(decide({"prob_up": 0.52}, 0.05)["action"], "flat")
        self.assertEqual(decide({"prob_up": 0.52}, 0.05)["reason"], "low_confidence")
        self.assertEqual(decide({"prob_up": 0.56}, 0.05)["action"], "long")
        self.assertEqual(decide({"prob_up": 0.44}, 0.05)["action"], "short")
        self.assertEqual(decide({"prob_up": 0.55}, 0.05)["action"], "long")  # the margin itself is outside the flat zone
        self.assertEqual(decide({"probabilities": {"up": 0.3, "down": 0.7}}, 0.05)["weight"], -1.0)

    def test_answer_without_probability_is_never_flat(self):
        self.assertEqual(decide({"prediction": "up"}, 0.05)["action"], "long")
        self.assertEqual(decide({"prediction": "down"}, 0.05)["action"], "short")

    def test_error_and_late_answers_are_flat(self):
        self.assertEqual(decide(None, 0.05)["reason"], "adapter_error")
        self.assertEqual(decide({"prediction": "up", "latency_ms": 3_600_001}, 0.05)["reason"], "late")
        self.assertEqual(decide({"prediction": "up", "latency_us": 3_600_000_000}, 0.05)["action"], "long")
        self.assertEqual(decide({"prob_up": float("nan")}, 0.05)["reason"], "adapter_error")
        self.assertEqual(decide({"garbage": 1}, 0.05)["reason"], "adapter_error")

    def test_latency_is_microseconds(self):
        self.assertEqual(decide({"prediction": "up", "latency_ms": 12.5}, 0.05)["latency_us"], 12500)

    def test_quantile_margin_sends_about_a_quarter_to_flat(self):
        probs = [0.5 + d / 100 for d in range(0, 40)]  # distances 0.00 .. 0.39
        margin = quantile_margin(probs, 0.25)
        flat = sum(decide({"prob_up": p}, margin)["action"] == "flat" for p in probs)
        self.assertAlmostEqual(flat / len(probs), 0.25, delta=0.03)

    def test_calibrate_skips_models_without_probabilities_and_hashes_sources(self):
        with tempfile.TemporaryDirectory() as tmp:
            a, b = Path(tmp) / "a.jsonl", Path(tmp) / "b.jsonl"
            a.write_text("\n".join(json.dumps({"id": str(i), "probabilities": {"up": 0.5 + i / 100, "down": 0.5 - i / 100}}) for i in range(20)) + "\n")
            b.write_text(json.dumps({"id": "1", "prediction": "up"}) + "\n")
            out = calibrate({"a": a, "b": b}, 0.25)
            self.assertEqual(list(out["models"]), ["a"])
            self.assertEqual(out["models"]["a"]["n"], 20)
            self.assertEqual(len(out["models"]["a"]["source_sha256"]), 64)
            margins = out["models"]
            config = load_config()
            self.assertEqual(margin_for("b", {m: v["margin"] for m, v in margins.items()}, config), config["flat_rule"]["default_margin"])

    def test_missing_margins_file_gives_empty(self):
        self.assertEqual(load_margins(Path("/nonexistent/margins.json")), {})


if __name__ == "__main__":
    unittest.main()
