"""One arena round: plan the model inputs, then settle model answers into paper-trading results.

`plan_round` builds the private plan (pair and time of each event) and the model-facing events, which carry only an
opaque id and the state text. `settle_round` applies the frozen policy and the simulator and returns the round record.
Standard library only; reading Warehouse files is in `arena.data`.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone

from . import policy, sim, state
from .data import HOUR

UTC = timezone.utc
SCHEMA = "arena-round/1"
LOOKBACK_HOURS = 170  # 169 closes ending at the first decision, which is one hour before the round start
DECISIONS = 168


def iso_round_id(start_ts: int) -> str:
    start = datetime.fromtimestamp(start_ts, UTC)
    if start.weekday() != 0 or start.hour or start.minute or start.second:
        raise ValueError("a round starts on Monday 00:00 UTC")
    year, week, _ = start.isocalendar()
    return f"{year}-W{week:02d}"


def needed_hours(start_ts: int) -> range:
    """Hourly bars needed for one round: lookback, 168 fills and the exit open."""
    return range(start_ts - LOOKBACK_HOURS * HOUR, start_ts + DECISIONS * HOUR + HOUR, HOUR)


def plan_round(config: dict, bars_by_pair: dict, series_map: dict, start_ts: int) -> dict:
    """Events (model-facing), plan (private) and market data (private) of a round. Raises on a missing bar."""
    round_id = iso_round_id(start_ts)
    pairs = config["pairs"]
    events, plan, market, per_pair_closes = [], [], {}, {}
    for pair in pairs:
        bars = bars_by_pair[pair]
        hours = list(needed_hours(start_ts))
        missing = [h for h in hours if h not in bars]
        if missing:
            raise ValueError(f"{pair}: {len(missing)} hourly bars missing for round {round_id}, first {missing[0]}")
        market[pair] = {"hour0": hours[0], "open": [bars[h]["open"] for h in hours], "close": [bars[h]["close"] for h in hours]}
    rows = []
    for k in range(DECISIONS):
        decision_ts = start_ts - HOUR + k * HOUR
        day = datetime.fromtimestamp(decision_ts, UTC).strftime("%Y-%m-%d")
        context = state.context_text(series_map, day)
        for pair in pairs:
            closes = state.decision_closes(bars_by_pair[pair], decision_ts, 169)
            rows.append((k, pair, decision_ts, state.build_state_a(closes, context)))
    for number, (k, pair, decision_ts, text) in enumerate(rows, 1):
        event_id = f"e{number:06d}"
        events.append({"id": event_id, "state": text})
        plan.append({"id": event_id, "pair": pair, "k": k, "decision_ts": decision_ts, "fill_ts": decision_ts + HOUR})
    return {"round_id": round_id, "start_ts": start_ts, "events": events, "plan": plan, "market": market,
            "input_sha256": state.input_hash([e["state"] for e in events])}


def _fills(market_pair: dict, start_ts: int) -> list[float]:
    base = market_pair["hour0"]
    return [market_pair["open"][(start_ts + k * HOUR - base) // HOUR] for k in range(DECISIONS + 1)]


def _closes_by_decision(market_pair: dict, start_ts: int) -> list[list[float]]:
    base = market_pair["hour0"]
    out = []
    for k in range(DECISIONS):
        decision_ts = start_ts - HOUR + k * HOUR
        end = (decision_ts - base) // HOUR  # index of the first hour not yet closed at the decision
        out.append(market_pair["close"][end - 169:end])
    return out


def _model_record(pair_runs: dict, extra: dict) -> dict:
    curves = [run["curve"] for run in pair_runs.values()]
    total = sim.account(curves)
    record = {"account": {"final_usd": round(total[-1], 2), "return_pct": round((total[-1] / total[0] - 1) * 100, 4),
                          "max_drawdown_pct": round(sim.max_drawdown_pct(total), 4),
                          "trades": sum(run["trades"] for run in pair_runs.values()),
                          "curve_usd": [round(v, 2) for v in total]},
              "per_pair": {pair: {"final_usd": round(run["final"], 2), "return_pct": round((run["final"] / run["curve"][0] - 1) * 100, 4),
                                  "max_drawdown_pct": round(sim.max_drawdown_pct(run["curve"]), 4), "trades": run["trades"]}
                           for pair, run in pair_runs.items()}}
    record.update(extra)
    return record


def settle_round(config: dict, margins: dict, planned: dict, responses: dict, fee_bps: float | None = None) -> dict:
    """Round record. `responses`: model id -> {event id: adapter row or None}. Journals are returned under `journals`."""
    start_ts, plan, market = planned["start_ts"], planned["plan"], planned["market"]
    cost = (config["execution"]["fee_bps"] + config["execution"]["slippage_bps"]) / 10000
    slot = policy.slot_usd(config)
    pairs = config["pairs"]
    fills = {pair: _fills(market[pair], start_ts) for pair in pairs}
    ups = {pair: sim.realized_up(fills[pair]) for pair in pairs}
    by_pair_k = {(item["pair"], item["k"]): item for item in plan}
    models, journals = [], {}
    for model_id, rows in sorted(responses.items()):
        margin = policy.margin_for(model_id, margins, config)
        pair_runs, journal, reasons, latencies = {}, [], {}, []
        counts = {"long": 0, "short": 0, "flat": 0}
        right = total_signal = 0
        brier_sum, brier_n = 0.0, 0
        for pair in pairs:
            weights = []
            for k in range(DECISIONS):
                item = by_pair_k[(pair, k)]
                answer = rows.get(item["id"])
                if answer is not None and "error" in answer:
                    answer = None
                decided = policy.decide(answer, margin, config["deadline_us"])
                weights.append(decided["weight"])
                counts[decided["action"]] += 1
                reasons[decided["reason"]] = reasons.get(decided["reason"], 0) + 1
                if decided["latency_us"] is not None:
                    latencies.append(decided["latency_us"] / 1000)
                if decided["action"] != "flat":
                    total_signal += 1
                    right += (decided["action"] == "long") == ups[pair][k]
                if decided["prob_up"] is not None:
                    brier_sum += (decided["prob_up"] - (1.0 if ups[pair][k] else 0.0)) ** 2
                    brier_n += 1
                journal.append({"k": k, "pair": pair, "decision_ts_us": item["decision_ts"] * 1_000_000,
                                "action": decided["action"], "reason": decided["reason"],
                                "prob_up": decided["prob_up"], "latency_us": decided["latency_us"]})
            pair_runs[pair] = sim.simulate(weights, fills[pair], slot, cost)
        journals[model_id] = journal
        models.append(_model_record(pair_runs, {
            "id": model_id, "flat_margin": margin,
            "decisions": {"total": len(journal), **counts, "reasons": dict(sorted(reasons.items()))},
            "accuracy": round(right / total_signal, 4) if total_signal else None,
            "brier": round(brier_sum / brier_n, 6) if brier_n else None,
            "latency_ms_p50": sim.percentile(latencies, 0.5), "latency_ms_p95": sim.percentile(latencies, 0.95)}))
    baselines = []
    seed, hours = config["baselines"]["random_seed"], config["baselines"]["momentum_hours"]
    for name in config["baselines"]["names"]:
        pair_runs = {}
        for pair in pairs:
            weights = sim.baseline_weights(name, _closes_by_decision(market[pair], start_ts), pair, seed, hours)
            pair_runs[pair] = sim.simulate(weights, fills[pair], slot, cost)
        baselines.append(_model_record(pair_runs, {"id": name}))
    ranking = sorted([{"id": m["id"], "kind": "model", "return_pct": m["account"]["return_pct"]} for m in models]
                     + [{"id": b["id"], "kind": "baseline", "return_pct": b["account"]["return_pct"]} for b in baselines],
                     key=lambda item: -item["return_pct"])
    record = {"schema_version": SCHEMA, "round_id": planned["round_id"], "config_version": config["config_version"],
              "window": {"start_us": start_ts * 1_000_000, "exit_us": (start_ts + DECISIONS * HOUR) * 1_000_000,
                         "decisions_per_pair": DECISIONS, "pairs": pairs, "slot_usd": round(slot, 2),
                         "start_equity_usd": config["start_equity_usd"]},
              "input_sha256": planned["input_sha256"], "models": models, "baselines": baselines, "ranking": ranking}
    return {"record": record, "journals": journals}


def canonical(record: dict) -> bytes:
    return json.dumps(record, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")


def record_hash(record: dict) -> str:
    return hashlib.sha256(canonical(record)).hexdigest()
