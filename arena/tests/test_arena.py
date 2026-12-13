import hashlib
import json
import math
import sys
import tempfile
import unittest
from pathlib import Path

from arena import adapters, data, invoke, policy, rnd, sim, state

HOUR = 3600
# Monday 2026-02-09 00:00 UTC
START = 1770595200


def synthetic_bars(start_ts, seed):
    bars, price = {}, 100.0 + seed
    for hour in rnd.needed_hours(start_ts):
        index = (hour - start_ts) // HOUR
        nxt = price * (1 + 0.004 * math.sin(index / 3.0 + seed))
        bars[hour] = {"open": price, "high": max(price, nxt), "low": min(price, nxt), "close": nxt, "volume": 1.0}
        price = nxt
    return bars


def small_config():
    config = policy.load_config()
    config["pairs"] = ["BTCUSDT", "ETHUSDT"]
    return config


class DataTests(unittest.TestCase):
    def test_month_names(self):
        self.assertEqual(data.month_names(1767225600, 1769904000 + 1), ["2026-01", "2026-02"])  # 2026-01-01 .. 2026-02-01 00:00:01
        self.assertEqual(data.month_names(1767225600, 1769904000), ["2026-01"])

    def test_hourly_bars_complete_incomplete_duplicate(self):
        base = START
        minutes = [(base + 60 * i, 1.0 + i, 2.0 + i, 0.5, 1.5 + i, 1.0) for i in range(60)]
        minutes += [(base + HOUR + 60 * i, 1, 1, 1, 1, 1) for i in range(59)]  # incomplete hour dropped
        bars = data.hourly_bars(minutes)
        self.assertEqual(list(bars), [base])
        self.assertEqual(bars[base]["open"], 1.0)
        self.assertEqual(bars[base]["close"], 60.5)
        self.assertEqual(bars[base]["volume"], 60.0)
        with self.assertRaises(ValueError):
            data.hourly_bars(minutes + [minutes[0]])

    def test_sessions_before_excludes_decision_day(self):
        series = [("2026-02-05", 1.0), ("2026-02-06", 2.0), ("2026-02-09", 3.0)]
        self.assertEqual(data.sessions_before(series, "2026-02-09", 5), [("2026-02-05", 1.0), ("2026-02-06", 2.0)])


class SeriesTests(unittest.TestCase):
    def test_scalar_and_ohlc_revisions(self):
        with tempfile.TemporaryDirectory() as tmp:
            for name, kind, obs in (("A", "daily_scalar", [{"session_date": "2026-01-02", "value": 5.0}, {"session_date": "2026-01-01", "value": None}]),
                                    ("B", "daily_ohlc", [{"session_date": "2026-01-02", "open": 1, "high": 3, "low": 1, "close": 2.5}])):
                base = Path(tmp) / "t" / name
                base.mkdir(parents=True)
                (base / "latest.json").write_text(json.dumps({"revision_sha256": "r"}))
                (base / "r.json").write_text(json.dumps({"schema_version": "daily-series/1", "series_id": f"t:{name}", "observation_kind": kind, "observations": obs}))
            self.assertEqual(data.load_series(tmp, "t:A"), [("2026-01-02", 5.0)])
            self.assertEqual(data.load_series(tmp, "t:B"), [("2026-01-02", 2.5)])


class SimTests(unittest.TestCase):
    COST = 0.0009

    def test_flat_keeps_slot(self):
        run = sim.simulate([0.0] * 3, [10, 11, 12, 13], 1000.0, self.COST)
        self.assertEqual(run["final"], 1000.0)
        self.assertEqual(run["trades"], 0)

    def test_long_and_short_with_costs(self):
        long_run = sim.simulate([1.0, 1.0], [100, 110, 121], 1000.0, self.COST)
        expected = 1000 * (1 - self.COST) * 1.1 * 1.1 * (1 - self.COST)
        self.assertAlmostEqual(long_run["final"], expected, 9)
        self.assertEqual(long_run["trades"], 2)  # entry and exit
        short_run = sim.simulate([-1.0], [100, 90], 1000.0, self.COST)
        self.assertAlmostEqual(short_run["final"], 1000 * (1 - self.COST) * 1.1 * (1 - self.COST), 9)

    def test_switch_costs_two_units(self):
        run = sim.simulate([1.0, -1.0], [100, 100, 100], 1000.0, self.COST)
        expected = 1000 * (1 - self.COST) * (1 - 2 * self.COST) * (1 - self.COST)
        self.assertAlmostEqual(run["final"], expected, 9)

    def test_bad_inputs(self):
        with self.assertRaises(ValueError):
            sim.simulate([1.0], [1.0], 1.0, 0.0)
        with self.assertRaises(ValueError):
            sim.simulate([1.0], [1.0, 0.0], 1.0, 0.0)

    def test_drawdown_and_account(self):
        self.assertAlmostEqual(sim.max_drawdown_pct([100, 120, 90, 110]), 25.0)
        self.assertEqual(sim.account([[1, 2], [3, 4]]), [4, 6])

    def test_baselines(self):
        closes = [[100.0 + i for i in range(169)], [300.0 - i for i in range(169)]]
        self.assertEqual(sim.baseline_weights("hold", closes, "X", "s", 24), [1.0, 1.0])
        self.assertEqual(sim.baseline_weights("flat", closes, "X", "s", 24), [0.0, 0.0])
        self.assertEqual(sim.baseline_weights("momentum_24h", closes, "X", "s", 24), [1.0, -1.0])
        a = sim.baseline_weights("random", closes * 50, "X", "s", 24)
        self.assertEqual(a, sim.baseline_weights("random", closes * 50, "X", "s", 24))
        self.assertNotEqual(a, sim.baseline_weights("random", closes * 50, "Y", "s", 24))
        self.assertTrue(set(a) <= {1.0, -1.0})


class StateTests(unittest.TestCase):
    def test_state_text(self):
        closes = [100.0 * (1.001 ** i) for i in range(169)]
        text = state.build_state_a(closes, " Daily context: x.")
        self.assertIn("next one-hour return", text)
        self.assertNotIn("BTC", text)
        returns = text.split("oldest to newest: ")[1].split(". Daily")[0].rstrip(".").split(", ")
        self.assertEqual(len(returns), 12)
        with self.assertRaises(ValueError):
            state.build_state_a(closes[:-1])

    def test_context_needs_history(self):
        series = {"cboe:VIX": [(f"2026-02-0{d}", 15.0 + d) for d in range(1, 8)]}
        text = state.context_text(series, "2026-02-09")
        self.assertIn("VIX 22.0", text)
        self.assertNotIn("S&P", text)
        self.assertEqual(state.context_text({}, "2026-02-09"), "")


class AdapterTests(unittest.TestCase):
    def test_pin_and_substitution(self):
        source = b'TASK = "next_7_day_price_direction"\nup = "The next seven-day return is strictly positive"\n'
        sha = hashlib.sha256(source).hexdigest()
        out = adapters.hourly_source(source, sha).decode()
        self.assertIn("next_1_hour_price_direction", out)
        self.assertIn("The next one-hour return is strictly positive", out)
        with self.assertRaises(ValueError):
            adapters.hourly_source(source, "0" * 64)
        other = b"print(1)\n"
        with self.assertRaises(ValueError):
            adapters.hourly_source(other, hashlib.sha256(other).hexdigest())

    def test_repo_adapters_match_pins(self):
        root = Path(__file__).resolve().parents[2]
        provenance = root / "results" / "model-provenance.json"
        for model_id in ("laya", "gliner25", "nico_open_jev", "kairos"):
            relative, sha = adapters.pinned_sha(provenance, model_id)
            adapters.hourly_source((root / relative).read_bytes(), sha)


class RoundTests(unittest.TestCase):
    def setUp(self):
        self.config = small_config()
        self.bars = {"BTCUSDT": synthetic_bars(START, 1), "ETHUSDT": synthetic_bars(START, 2)}
        series = [(f"2026-01-{d:02d}", 15.0 + d % 3) for d in range(1, 31)] + [(f"2026-02-{d:02d}", 16.0) for d in range(1, 12)]
        self.series = {"cboe:VIX": series}
        self.planned = rnd.plan_round(self.config, self.bars, self.series, START)

    def test_plan_shape_and_hiding(self):
        planned = self.planned
        self.assertEqual(planned["round_id"], "2026-W07")
        self.assertEqual(len(planned["events"]), 168 * 2)
        self.assertEqual(set(planned["events"][0]), {"id", "state"})
        self.assertNotIn("BTC", planned["events"][0]["state"])
        first = planned["plan"][0]
        self.assertEqual((first["k"], first["fill_ts"] - first["decision_ts"]), (0, HOUR))
        self.assertEqual(first["decision_ts"], START - HOUR)
        self.assertEqual(planned["plan"][-1]["decision_ts"], START + 166 * HOUR)

    def test_plan_is_causal(self):
        # changing a future bar must not change any earlier event's state
        bars = {p: dict(b) for p, b in self.bars.items()}
        last = START + 168 * HOUR
        bars["BTCUSDT"][last] = {**bars["BTCUSDT"][last], "open": 999.0, "close": 999.0}
        other = rnd.plan_round(self.config, bars, self.series, START)
        self.assertEqual(other["input_sha256"], self.planned["input_sha256"])

    def test_missing_bar_raises(self):
        bars = {p: dict(b) for p, b in self.bars.items()}
        del bars["ETHUSDT"][START + 5 * HOUR]
        with self.assertRaises(ValueError):
            rnd.plan_round(self.config, bars, self.series, START)

    def test_not_monday_raises(self):
        with self.assertRaises(ValueError):
            rnd.iso_round_id(START + HOUR)

    def answers(self, action):
        rows = {}
        for item in self.planned["plan"]:
            p = 0.9 if action == "long" else 0.1
            rows[item["id"]] = {"id": item["id"], "prediction": "up" if p > 0.5 else "down",
                                "probabilities": {"up": p, "down": 1 - p}, "latency_ms": 5.0}
        return rows

    def test_settle_matches_baselines_and_flat(self):
        responses = {"always_long": self.answers("long"), "always_short": self.answers("short"),
                     "broken": {item["id"]: {"id": item["id"], "error": "TimeoutError"} for item in self.planned["plan"]}}
        out = rnd.settle_round(self.config, {}, self.planned, responses)
        record = out["record"]
        models = {m["id"]: m for m in record["models"]}
        baselines = {b["id"]: b for b in record["baselines"]}
        self.assertEqual(models["broken"]["account"]["final_usd"], 100000.0)
        self.assertEqual(models["broken"]["account"]["trades"], 0)
        self.assertEqual(models["broken"]["decisions"]["reasons"], {"adapter_error": 336})
        self.assertEqual(baselines["flat"]["account"]["final_usd"], 100000.0)
        self.assertEqual(models["always_long"]["account"]["final_usd"], baselines["hold"]["account"]["final_usd"])
        self.assertEqual(models["always_long"]["decisions"]["long"], 336)
        long_ret, short_ret = models["always_long"]["account"]["return_pct"], models["always_short"]["account"]["return_pct"]
        self.assertLess(short_ret, 0 if long_ret > 0 else short_ret + 1)
        self.assertEqual(len(models["always_long"]["account"]["curve_usd"]), 169)
        self.assertEqual(record["window"]["slot_usd"], 50000.0)
        self.assertEqual(len(out["journals"]["always_long"]), 336)
        self.assertEqual(rnd.record_hash(record), rnd.record_hash(json.loads(json.dumps(record))))

    def test_settle_uses_per_model_margin(self):
        rows = {item["id"]: {"id": item["id"], "prediction": "up", "probabilities": {"up": 0.52, "down": 0.48}, "latency_ms": 1.0}
                for item in self.planned["plan"]}
        loose = rnd.settle_round(self.config, {"m": 0.01}, self.planned, {"m": rows})["record"]["models"][0]
        tight = rnd.settle_round(self.config, {"m": 0.05}, self.planned, {"m": rows})["record"]["models"][0]
        self.assertEqual(loose["decisions"]["flat"], 0)
        self.assertEqual(tight["decisions"]["flat"], 336)

    def test_late_answer_is_flat(self):
        rows = {item["id"]: {"id": item["id"], "prediction": "up", "probabilities": {"up": 0.9, "down": 0.1}, "latency_ms": 4_000_000.0}
                for item in self.planned["plan"]}
        model = rnd.settle_round(self.config, {}, self.planned, {"slow": rows})["record"]["models"][0]
        self.assertEqual(model["decisions"]["reasons"], {"late": 336})


class CliTests(unittest.TestCase):
    def test_settle_roundtrip_writes_hashed_record_and_journals(self):
        from arena import cli
        config = policy.load_config()
        bars = {pair: synthetic_bars(START, i) for i, pair in enumerate(config["pairs"])}
        series = {"cboe:VIX": [(f"2026-01-{d:02d}", 15.0 + d % 3) for d in range(1, 31)] + [(f"2026-02-{d:02d}", 16.0) for d in range(1, 12)]}
        planned = rnd.plan_round(config, bars, series, START)
        with tempfile.TemporaryDirectory() as tmp:
            out, results = Path(tmp) / "state", Path(tmp) / "results"
            out.mkdir()
            cli.write_jsonl(out / "events.jsonl", planned["events"])
            cli.write_json(out / "plan.json", planned["plan"])
            cli.write_json(out / "market.json", planned["market"])
            cli.write_json(out / "meta.json", {"round_id": planned["round_id"], "start_ts": START, "input_sha256": planned["input_sha256"],
                                               "source": "legacy", "series_revisions": {"cboe:VIX": "r"}})
            for model, p in (("modela", 0.9), ("modelb", 0.1)):
                cli.write_jsonl(out / f"responses-{model}.jsonl", [
                    {"id": e["id"], "prediction": "up" if p > 0.5 else "down", "probabilities": {"up": p, "down": 1 - p}, "latency_ms": 3.0}
                    for e in planned["events"]])
            cli.write_jsonl(out / "responses-partial.jsonl", [{"id": planned["events"][0]["id"], "prediction": "up"}])  # incomplete: skipped
            cli.write_jsonl(out / "responses-modela.s0.jsonl", [])  # shard part: ignored
            cli.main(["settle", "--out", str(out), "--results", str(results), "--mode", "replay"])
            record = json.loads((results / "2026-W07.json").read_text())
            self.assertEqual(sorted(m["id"] for m in record["models"]), ["modela", "modelb"])
            self.assertEqual(record["mode"], "replay")
            self.assertIn("Diagnostic only", record["note"])
            digest = record.pop("sha256")
            self.assertEqual(digest, rnd.record_hash(record))
            self.assertEqual(set(record["journal_sha256"]), {"modela", "modelb"})
            self.assertTrue((results / "2026-W07.journals" / "modela.jsonl.gz").is_file())
            self.assertEqual(len(record["baselines"]), 4)


FAKE_ADAPTER = """
import json, sys
for line in sys.stdin:
    event = json.loads(line)
    if event["id"] == "e000003":
        sys.exit(3)
    print(json.dumps({"id": event["id"], "prediction": "up", "probabilities": {"up": 0.7, "down": 0.3}}), flush=True)
"""


class InvokeTests(unittest.TestCase):
    def test_failed_event_becomes_error_row_and_run_continues(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp) / "fake.py"
            script.write_text(FAKE_ADAPTER)
            events = [{"id": f"e{i:06d}", "state": "x"} for i in range(1, 7)]
            out = Path(tmp) / "r.jsonl"
            errors = invoke.run_events([sys.executable, str(script)], {}, events, out, 20)
            rows = invoke.read_rows(out)
            self.assertEqual(errors, 1)
            self.assertEqual([r["id"] for r in rows], [e["id"] for e in events])
            self.assertIn("error", rows[2])
            self.assertEqual(rows[3]["prediction"], "up")
            self.assertEqual(invoke.run_events([sys.executable, str(script)], {}, events, out, 20), 1)  # resume is a no-op

    def test_sharded_merge_keeps_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp) / "fake.py"
            script.write_text(FAKE_ADAPTER.replace("e000003", "none"))
            events = [{"id": f"e{i:06d}", "state": "x"} for i in range(1, 12)]
            out = Path(tmp) / "r.jsonl"
            invoke.run_sharded([sys.executable, str(script)], {}, events, out, 20, 3)
            self.assertEqual([r["id"] for r in invoke.read_rows(out)], [e["id"] for e in events])

    def test_too_many_failures_abort(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp) / "dead.py"
            script.write_text("import sys\nsys.exit(1)\n")
            events = [{"id": f"e{i:06d}", "state": "x"} for i in range(1, 40)]
            with self.assertRaises(RuntimeError):
                invoke.run_events([sys.executable, str(script)], {}, events, Path(tmp) / "r.jsonl", 5)


if __name__ == "__main__":
    unittest.main()
