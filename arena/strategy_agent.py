#!/usr/bin/env python3
"""A general LLM that trades the arena with the Control Panel strategy cards in its prompt.

One request per decision hour: the nine opaque states of that hour (labels A..I, no coin names) and the cached
strategy pack. The answer (long, short or flat with a confidence per label) becomes the usual arena response row
(probabilities up and down; flat is 0.5), so `arena settle` treats it like any other model.

  OPENROUTER_API_KEY=... python3 -m arena.strategy_agent --state STATE_DIR --pack PACK.txt \
      --model anthropic/claude-sonnet-5.5 --id sonnet_5_5_strategies [--limit-hours N]

Writes STATE_DIR/responses-<id>.jsonl; resumes after a stop (hours already answered are skipped)."""

import argparse
import hashlib
import json
import os
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

ENDPOINT = "https://openrouter.ai/api/v1/chat/completions"
LABELS = "ABCDEFGHI"

INSTRUCTIONS = """You trade nine anonymous crypto perpetual instruments on a one-hour horizon in a paper-trading arena.
Every hour you get the state of each instrument (completed hourly candles as relative returns, daily macro context, derivatives, intraday and swing structure, news if any) and decide for the next hour: long, short or flat.
Below is the trading knowledge base of the desk: strategy cards with setups, entries and invalidations. Most cards were written for daily US-market data and need indicators that are not in the state; use a card only when the state contains what its setup needs, and treat a card as a hypothesis, not as a signal. When no card applies and the state shows no edge, answer flat. Fees are 9 basis points per side, so a trade needs a real reason.
Answer with one JSON object and nothing else: {"A": {"action": "long|short|flat", "confidence": 0.5-0.95}, ... "I": {...}}. Confidence is your probability that the action is right; flat has confidence 0.5.

STRATEGY CARDS
"""


def call(key, model, pack, user, retries=4):
    body = {
        "model": model,
        "temperature": 0,
        "max_tokens": 700,
        "messages": [
            {"role": "system", "content": [{"type": "text", "text": INSTRUCTIONS + pack, "cache_control": {"type": "ephemeral"}}]},
            {"role": "user", "content": user},
        ],
    }
    for attempt in range(retries):
        request = Request(ENDPOINT, data=json.dumps(body).encode(), headers={"Authorization": "Bearer " + key, "Content-Type": "application/json"})
        try:
            started = time.perf_counter()
            with urlopen(request, timeout=180) as response:
                data = json.loads(response.read())
            return data, (time.perf_counter() - started) * 1000
        except (HTTPError, URLError, OSError, ValueError):
            time.sleep(2 + 3 * attempt)
    raise RuntimeError("request failed after retries")


def parse(text):
    match = re.search(r"\{.*\}", text, re.S)
    answers = json.loads(match.group(0))
    out = {}
    for label in LABELS:
        item = answers.get(label) or {}
        action = str(item.get("action", "flat")).lower()
        conf = item.get("confidence", 0.5)
        conf = min(0.95, max(0.5, float(conf))) if isinstance(conf, (int, float)) else 0.5
        out[label] = (action if action in ("long", "short") else "flat", conf if action in ("long", "short") else 0.5)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--state", required=True)
    ap.add_argument("--pack", required=True)
    ap.add_argument("--model", required=True)
    ap.add_argument("--id", required=True)
    ap.add_argument("--limit-hours", type=int, default=0)
    ap.add_argument("--workers", type=int, default=4)
    args = ap.parse_args()
    key = os.environ["OPENROUTER_API_KEY"]
    state = Path(args.state)
    pack = Path(args.pack).read_text(encoding="utf-8")
    events = [json.loads(line) for line in (state / "events.jsonl").read_text().splitlines() if line.strip()]
    hours = [events[i:i + 9] for i in range(0, len(events), 9)]
    if any(len(h) != 9 for h in hours):
        sys.exit("events are not nine per hour")
    out_path = state / f"responses-{args.id}.jsonl"
    done = set()
    if out_path.exists():
        done = {json.loads(line)["id"] for line in out_path.read_text().splitlines() if line.strip()}
    todo = [h for h in hours if not all(e["id"] in done for e in h)]
    if args.limit_hours:
        todo = todo[: args.limit_hours]
    totals = {"in": 0, "out": 0, "cached": 0, "failed": 0}

    def work(hour):
        user = "Decide the next hour for each instrument.\n\n" + "\n\n".join(f"{LABELS[i]}: {e['state']}" for i, e in enumerate(hour))
        try:
            data, ms = call(key, args.model, pack, user)
            answers = parse(data["choices"][0]["message"]["content"])
            usage = data.get("usage") or {}
            cached = (usage.get("prompt_tokens_details") or {}).get("cached_tokens", 0)
        except Exception as error:  # a failed hour is left out, the policy turns it into flat
            return hour, None, str(error)[:80], 0, {}
        rows = []
        for i, e in enumerate(hour):
            action, conf = answers[LABELS[i]]
            p_up = conf if action == "long" else (1 - conf if action == "short" else 0.5)
            rows.append({"id": e["id"], "prediction": "up" if p_up >= 0.5 else "down", "probabilities": {"up": round(p_up, 4), "down": round(1 - p_up, 4)}, "latency_ms": round(ms, 3),
                         "api": {"model": data.get("model", args.model), "input_tokens": usage.get("prompt_tokens"), "cached_tokens": cached, "output_tokens": usage.get("completion_tokens")}})
        return hour, rows, None, ms, usage

    with ThreadPoolExecutor(args.workers) as pool, out_path.open("a") as handle:
        for hour, rows, error, ms, usage in pool.map(work, todo):
            if rows is None:
                totals["failed"] += 1
                print("failed hour", hour[0]["id"], error, flush=True)
                continue
            for row in rows:
                handle.write(json.dumps(row, sort_keys=True) + "\n")
            handle.flush()
            totals["in"] += usage.get("prompt_tokens") or 0
            totals["out"] += usage.get("completion_tokens") or 0
            totals["cached"] += (usage.get("prompt_tokens_details") or {}).get("cached_tokens", 0)
    print(json.dumps({"hours": len(todo), **totals, "pack_sha256": hashlib.sha256(pack.encode()).hexdigest()}))


if __name__ == "__main__":
    main()
