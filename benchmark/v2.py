#!/usr/bin/env python3
"""Weekly benchmark v2: layered model inputs, LLM runs and a paired evaluation.

The decisions and outcomes are the frozen v1 ones (data/weekly-v1/settlements.jsonl). Layers are built by
benchmark/layers/*.py into data/weekly-v2/layers/<layer>.jsonl. Variants switch layers on and off:

  V0  v1 text only (28 daily returns)             V3  V2 + Control Panel strategy cards in the system prompt
  V1  + multi-timeframe candles                   (news layer: no historical coverage, see layers/news.REPORT.md;
  V2  + macro (SPX, VIX, VVIX, 10Y, CP-09)         it is used only when a news.jsonl row exists)

  python3 benchmark/v2.py build --variant V2
  OPENROUTER_API_KEY=... python3 benchmark/v2.py run --variant V2 --model anthropic/claude-sonnet-5.5 --id sonnet55 --since 2025-03-01
  python3 benchmark/v2.py eval --since 2025-03-01 data/weekly-v2/runs/*.jsonl
"""
import argparse
import importlib.util
import json
import math
import os
import random
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent.parent
V1 = ROOT / "data" / "weekly-v1"
V2 = ROOT / "data" / "weekly-v2"
LAYERS = V2 / "layers"
RUNS = V2 / "runs"
PACK = Path(os.environ.get("CP_STRATEGY_PACK", "/Users/suenot/arena-run/strategy-pack.txt"))

VARIANTS = {
    "V0": [],
    "V1": ["candles"],
    "V2": ["candles", "macro"],
    "V3": ["candles", "macro"],  # plus the strategy cards in the system prompt
}
TITLES = {"candles": "Candles on several timeframes (relative values)", "macro": "Macro context", "news": "Headlines of the previous 7 days"}

SYSTEM = (
    "You are a quantitative forecaster. Each request gives anonymized features of one crypto perpetual futures contract "
    "at the Monday 00:00 UTC decision time. Estimate the probability that its return over the next seven days is positive. "
    "Use only the given features. The base rate is close to even, so keep probabilities moderate unless the evidence is strong, "
    "but you must always take a side: p_up must never be exactly 0.5 (use 0.45 or 0.55 when the evidence is weak). "
    "Reply with JSON only: {\"p_up\": <number between 0.05 and 0.95>}."
)
CARDS_NOTE = (
    "\n\nBelow is a library of trading strategy cards from the Control Panel course (mostly equity and volatility setups). "
    "Use a card as a lens only when the given features match its setup; ignore cards that do not apply.\n\n"
)


def read_jsonl(path):
    return [json.loads(line) for line in Path(path).read_text(encoding="utf-8").splitlines() if line.strip()]


def layer_rows(name):
    path = LAYERS / f"{name}.jsonl"
    return {row["id"]: row["text"] for row in read_jsonl(path)} if path.exists() else {}


def build_inputs(variant):
    base = {row["id"]: row["state"] for row in read_jsonl(V1 / "events.jsonl")}
    layers = {name: layer_rows(name) for name in VARIANTS[variant]}
    out = {}
    for event_id, state in base.items():
        parts = [state]
        for name, rows in layers.items():
            if event_id in rows:
                parts.append(f"{TITLES[name]}:\n{rows[event_id]}")
            elif name != "news":  # a missing news block simply means no headlines were found
                parts.append(f"{TITLES[name]}: not available.")
        out[event_id] = "\n\n".join(parts)
    return out


def system_prompt(variant):
    if variant == "V3":
        return SYSTEM + CARDS_NOTE + PACK.read_text(encoding="utf-8")
    return SYSTEM


def call(key, model, system, user, retries=5):
    body = {
        "model": model, "temperature": 0, "max_tokens": 4000, "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}]},
            {"role": "user", "content": user},
        ],
    }
    request = Request("https://openrouter.ai/api/v1/chat/completions", data=json.dumps(body).encode(),
                      headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"})
    for attempt in range(retries):
        started = time.monotonic()
        try:
            with urlopen(request, timeout=120) as response:
                data = json.loads(response.read())
            return data, (time.monotonic() - started) * 1000
        except (HTTPError, URLError, TimeoutError) as error:
            if attempt == retries - 1:
                raise
            time.sleep(2 ** attempt + (5 if isinstance(error, HTTPError) and error.code == 429 else 0))


def parse_p_up(text):
    if isinstance(text, list):
        text = "".join(part.get("text", "") for part in text if isinstance(part, dict))
    match = re.search(r"\{.*?\}", text or "", re.S)
    value = float(json.loads(match.group(0))["p_up"])
    if value == 0.5:
        value = 0.499  # a tie counts as down; keep the stated side explicit
    return min(0.95, max(0.05, value))


def run(args):
    key = os.environ["OPENROUTER_API_KEY"]
    settlements = read_jsonl(V1 / "settlements.jsonl")
    inputs = build_inputs(args.variant)
    system = system_prompt(args.variant)
    RUNS.mkdir(parents=True, exist_ok=True)
    out_path = RUNS / f"{args.id}-{args.variant}.jsonl"
    done = {row["id"] for row in read_jsonl(out_path)} if out_path.exists() else set()
    todo = [row["id"] for row in settlements if row["asof"] >= args.since and row["id"] not in done]
    if args.limit:
        todo = todo[: args.limit]
    totals = {"in": 0, "out": 0, "cached": 0, "failed": 0}

    def work(event_id):
        try:
            data, ms = call(key, args.model, system, inputs[event_id])
            p_up = parse_p_up(data["choices"][0]["message"]["content"])
            usage = data.get("usage") or {}
        except Exception as error:  # a failed id is left out and counted
            return event_id, None, str(error)[:80], 0, {}
        return event_id, p_up, None, ms, usage

    with ThreadPoolExecutor(args.workers) as pool, out_path.open("a") as handle:
        for event_id, p_up, error, ms, usage in pool.map(work, todo):
            if p_up is None:
                totals["failed"] += 1
                print("failed", event_id, error, flush=True)
                continue
            p_up = round(p_up, 4)
            handle.write(json.dumps({"id": event_id, "prediction": "up" if p_up > 0.5 else "down",
                                     "probabilities": {"up": p_up, "down": round(1 - p_up, 4)}, "latency_ms": round(ms, 3),
                                     "api": {"input_tokens": usage.get("prompt_tokens"), "output_tokens": usage.get("completion_tokens"),
                                             "cached_tokens": (usage.get("prompt_tokens_details") or {}).get("cached_tokens", 0)}},
                                    sort_keys=True) + "\n")
            handle.flush()
            totals["in"] += usage.get("prompt_tokens") or 0
            totals["out"] += usage.get("completion_tokens") or 0
            totals["cached"] += (usage.get("prompt_tokens_details") or {}).get("cached_tokens", 0)
    print(json.dumps({"requested": len(todo), **totals}))


# ---------------------------------------------------------------- evaluation

def load_replay():
    spec = importlib.util.spec_from_file_location("bench_run", ROOT / "benchmark" / "run.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.replay


def metrics_of(rows, probs):
    """rows: settlement rows; probs: id -> p_up. Accuracy, Brier, log loss."""
    n = len(rows)
    acc = sum((probs[r["id"]] > 0.5) == bool(r["up"]) for r in rows) / n
    brier = sum((probs[r["id"]] - r["up"]) ** 2 for r in rows) / n
    eps = 1e-6
    logloss = -sum(math.log(max(eps, probs[r["id"]] if r["up"] else 1 - probs[r["id"]])) for r in rows) / n
    return {"n": n, "accuracy": acc, "brier": brier, "log_loss": logloss}


def long_cash_return(replay, rows, probs):
    """Mean over pairs of the long/cash return (weight 1 when p_up > 0.5) with v1 costs."""
    by_pair = {}
    for r in rows:
        by_pair.setdefault(r["pair"], []).append(r)
    returns = []
    for pair_rows in by_pair.values():
        pair_rows.sort(key=lambda r: r["asof"])
        decisions = {r["id"]: {"target_weight": 1.0 if probs[r["id"]] > 0.5 else 0.0} for r in pair_rows}
        metrics, _ = replay(pair_rows, decisions, 5.0, 4.0)
        returns.append(metrics["return_pct"])
    return sum(returns) / len(returns)


def cluster_bootstrap(rows, stat, draws=1000, seed=7):
    """95% interval of stat(rows) resampling whole decision weeks (the nine pairs of a week stay together)."""
    weeks = {}
    for r in rows:
        weeks.setdefault(r["asof"], []).append(r)
    keys = sorted(weeks)
    rng = random.Random(seed)
    values = []
    for _ in range(draws):
        sample = [r for k in (rng.choice(keys) for _ in keys) for r in weeks[k]]
        values.append(stat(sample))
    values.sort()
    return values[int(0.025 * draws)], values[int(0.975 * draws) - 1]


def p_up_of(row):
    """Probability of up from a response row; an answer with only a prediction counts as 0.55 / 0.45."""
    if "probabilities" in row:
        return float(row["probabilities"]["up"])
    if row.get("prob_up") is not None:
        return float(row["prob_up"])
    return 0.55 if row["prediction"] == "up" else 0.45


def evaluate(args):
    prediction_only = set()
    settlements = {r["id"]: r for r in read_jsonl(V1 / "settlements.jsonl") if r["asof"] >= args.since}
    runs = {}
    for path in args.runs:
        name = Path(path).stem
        raw = [r for r in read_jsonl(path) if r["id"] in settlements]
        rows = {r["id"]: p_up_of(r) for r in raw}
        if any("probabilities" not in r and "prob_up" not in r for r in raw):
            prediction_only.add(name)  # answers are up/down only: no honest probability, so no Brier or log loss
        runs[name] = rows
    common = set(settlements)
    for rows in runs.values():
        common &= set(rows)
    rows = sorted((settlements[i] for i in common), key=lambda r: (r["asof"], r["id"]))
    if not rows:
        sys.exit("no common ids across the given runs")
    replay = load_replay()
    contenders = dict(runs)
    contenders["baseline:always_up"] = {r["id"]: 0.55 for r in rows}
    contenders["baseline:momentum_7d"] = {r["id"]: 0.55 if r["momentum_7d"] > 0 else 0.45 for r in rows}
    contenders["baseline:reversal_7d"] = {r["id"]: 0.45 if r["momentum_7d"] > 0 else 0.55 for r in rows}
    contenders["baseline:cash"] = {r["id"]: 0.45 for r in rows}  # always down = stay in cash; probability 0.5 would count as down too
    weeks = len({r["asof"] for r in rows})
    result = {"since": args.since, "decisions": len(rows), "weeks": weeks, "pairs": len({r["pair"] for r in rows}), "contenders": {}}
    ref = contenders["baseline:always_up"]
    for name, probs in contenders.items():
        m = metrics_of(rows, probs)
        m["return_pct_mean_pair"] = long_cash_return(replay, rows, probs)
        if name in prediction_only:
            m["brier"] = None
            m["log_loss"] = None
            m["prediction_only"] = True
        m["accuracy_ci95"] = cluster_bootstrap(rows, lambda s, p=probs: metrics_of(s, p)["accuracy"], args.draws)
        if name not in prediction_only:
            m["brier_ci95"] = cluster_bootstrap(rows, lambda s, p=probs: metrics_of(s, p)["brier"], args.draws)
        if name != "baseline:always_up":
            m["accuracy_minus_always_up_ci95"] = cluster_bootstrap(
                rows, lambda s, p=probs: metrics_of(s, p)["accuracy"] - metrics_of(s, ref)["accuracy"], args.draws)
        result["contenders"][name] = m
    out = ROOT / "results" / "v2"
    out.mkdir(parents=True, exist_ok=True)
    (out / f"summary-{args.since}.json").write_text(json.dumps(result, indent=1, sort_keys=True) + "\n")
    if args.site:
        coverage = {p.name.split(".")[0]: json.loads(p.read_text()) for p in sorted(LAYERS.glob("*.coverage.json"))}
        target = ROOT / "site" / "data" / "v2.json"
        site = json.loads(target.read_text()) if target.exists() else {"schema": "jev-bench/v2/2", "panels": {}}
        site["generated_at_us"] = int(time.time() * 1e6)
        site["variants"] = {k: v for k, v in VARIANTS.items()}
        site["coverage"] = coverage
        site["panels"][args.panel] = {"title": args.title or args.panel, **result}
        target.write_text(json.dumps(site, sort_keys=True) + "\n")
    print(f"decisions {len(rows)} weeks {weeks} since {args.since}")
    print(f"{'contender':34} {'acc':>6} {'acc 95%':>15} {'brier':>6} {'ret%':>7}  acc-minus-always-up 95%")
    for name, m in sorted(result["contenders"].items(), key=lambda kv: -kv[1]["accuracy"]):
        lo, hi = m["accuracy_ci95"]
        d = m.get("accuracy_minus_always_up_ci95")
        print(f"{name:34} {m['accuracy']*100:6.1f} [{lo*100:5.1f},{hi*100:5.1f}] {(m['brier'] if m['brier'] is not None else float('nan')):6.4f} {m['return_pct_mean_pair']:7.1f}  " + (f"[{d[0]*100:+.1f},{d[1]*100:+.1f}]" if d else ""))


def build(args):
    inputs = build_inputs(args.variant)
    sample = next(iter(inputs.values()))
    out = V2 / f"inputs-{args.variant}.jsonl"
    out.write_text("".join(json.dumps({"id": k, "state": v}, sort_keys=True) + "\n" for k, v in inputs.items()), encoding="utf-8")
    print(f"{args.variant}: {len(inputs)} rows, {len(sample)} chars in the first row, written to {out}")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build"); b.add_argument("--variant", choices=VARIANTS, required=True); b.set_defaults(fn=build)
    r = sub.add_parser("run")
    r.add_argument("--variant", choices=VARIANTS, required=True); r.add_argument("--model", required=True); r.add_argument("--id", required=True)
    r.add_argument("--since", default="2025-03-01"); r.add_argument("--limit", type=int, default=0); r.add_argument("--workers", type=int, default=6)
    r.set_defaults(fn=run)
    e = sub.add_parser("eval")
    e.add_argument("--since", default="2025-03-01"); e.add_argument("--draws", type=int, default=1000); e.add_argument("--site", action="store_true"); e.add_argument("--panel", default="main"); e.add_argument("--title", default=""); e.add_argument("runs", nargs="+")
    e.set_defaults(fn=evaluate)
    args = parser.parse_args()
    args.fn(args)


if __name__ == "__main__":
    main()
