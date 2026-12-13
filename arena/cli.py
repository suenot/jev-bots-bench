"""Arena command line: prepare a round, invoke the models, settle the answers.

  python3 -m arena prepare --week 2026-02-09 --root <warehouse> --series-dir <daily-series> --out <state>/2026-W07
  python3 -m arena invoke  --out <state>/2026-W07 --bench-root <jev-bots-bench dir> --models laya,gliner25
  python3 -m arena settle  --out <state>/2026-W07 --results results/rounds --mode replay

`prepare` needs pyarrow and the Warehouse mount (server1). `invoke` starts the pinned adapters and the API clients.
`settle` needs only the standard library.
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import os
import shutil
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from . import adapters, data, invoke, policy, rnd, state

ROOT = Path(__file__).resolve().parent.parent
UTC = timezone.utc


def write_json(path: Path, value) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(value, sort_keys=True, indent=1, allow_nan=False) + "\n")


def write_jsonl(path: Path, rows: list) -> None:
    Path(path).write_text("".join(json.dumps(r, sort_keys=True, allow_nan=False) + "\n" for r in rows))


def sha256_file(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def monday_ts(day: str) -> int:
    start = datetime.strptime(day, "%Y-%m-%d").replace(tzinfo=UTC)
    if start.weekday() != 0:
        raise ValueError(f"{day} is not a Monday")
    return int(start.timestamp())


def cmd_prepare(args) -> None:
    config = policy.load_config()
    start_ts = monday_ts(args.week)
    needed = rnd.needed_hours(start_ts)
    series_map, revisions = {}, {}
    for series_id in config["state"]["context_series"]:
        series_map[series_id] = data.load_series(args.series_dir, series_id)
        provider, name = series_id.split(":")
        revisions[series_id] = json.loads((Path(args.series_dir) / provider / name / "latest.json").read_text())["revision_sha256"]
    bars_by_pair = {}
    for pair in config["pairs"]:
        minutes = data.read_minutes(args.root, pair, needed.start, needed.stop, args.source)
        bars_by_pair[pair] = data.hourly_bars(minutes)
    planned = rnd.plan_round(config, bars_by_pair, series_map, start_ts)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    write_jsonl(out / "events.jsonl", planned["events"])
    write_json(out / "plan.json", planned["plan"])
    write_json(out / "market.json", planned["market"])
    write_json(out / "meta.json", {"round_id": planned["round_id"], "start_ts": start_ts, "input_sha256": planned["input_sha256"],
                                   "source": args.source, "series_revisions": revisions,
                                   "events": len(planned["events"]), "prepared_at_us": int(time.time() * 1_000_000)})
    print(f"round {planned['round_id']}: {len(planned['events'])} events, input {planned['input_sha256'][:12]}")


def cmd_prepare_b(args) -> None:
    """Track B inputs of an already prepared round: the same events and plan, the state text extended by one variant.

    The extras directory holds bars.json (hourly OHLC by pair), features/<COIN>.json (derivatives), cp-detections/<date>.json
    (rule panel as of that day) and optionally news/<date>.jsonl. Events keep their ids and order, so a variant is paired
    one to one with track A. The record is written under the round id plus the variant, e.g. 2026-W07-D."""
    from . import state_b
    src, out, extras = Path(args.src), Path(args.out), Path(args.extras)
    events = [json.loads(line) for line in (src / "events.jsonl").read_text().splitlines() if line.strip()]
    plan = json.loads((src / "plan.json").read_text())
    meta = json.loads((src / "meta.json").read_text())
    bars = {pair: {int(k): v for k, v in rows.items()} for pair, rows in json.loads((extras / "bars.json").read_text()).items()}
    features = {pair: json.loads((extras / "features" / f"{pair[:-4]}.json").read_text()) for pair in bars}
    detections, headlines = {}, state_b.load_headlines(extras / "news") if "news" in state_b.VARIANTS[args.variant] else None
    new_events = []
    for event, item in zip(events, plan):
        if event["id"] != item["id"]:
            raise SystemExit("events and plan are out of step")
        day = datetime.fromtimestamp(item["decision_ts"], timezone.utc).strftime("%Y-%m-%d")
        if day not in detections:
            path = extras / "cp-detections" / f"{day}.json"
            detections[day] = json.loads(path.read_text()) if path.exists() else []
        text = state_b.build_variant(args.variant, event["state"], features=features[item["pair"]], bars=bars[item["pair"]],
                                     decision_ts=item["decision_ts"], detections=detections[day],
                                     headlines=state_b.headlines_for(headlines, item["pair"], item["decision_ts"]) if headlines is not None else None)
        new_events.append({"id": event["id"], "state": text})
    out.mkdir(parents=True, exist_ok=True)
    write_jsonl(out / "events.jsonl", new_events)
    for name in ("plan.json", "market.json"):
        (out / name).write_text((src / name).read_text())
    meta.update({"round_id": f"{meta['round_id']}-{args.variant}", "track": "B", "variant": args.variant,
                 "base_input_sha256": meta["input_sha256"], "input_sha256": state.input_hash([e["state"] for e in new_events]),
                 "prepared_at_us": int(time.time() * 1_000_000)})
    write_json(out / "meta.json", meta)
    longest = max(len(e["state"]) for e in new_events)
    print(f"round {meta['round_id']}: {len(new_events)} events, longest state {longest} chars, input {meta['input_sha256'][:12]}")


def model_specs(bench_root: Path, wanted: list) -> list:
    registry = json.loads((Path(__file__).resolve().parent / "models.json").read_text())["models"]
    specs = {m["id"]: m for m in registry}
    unknown = [m for m in wanted if m not in specs]
    if unknown:
        raise SystemExit(f"unknown models: {unknown}")
    return [specs[m] for m in wanted]


def build_command(spec: dict, bench_root: Path, repo_root: Path) -> tuple:
    provenance = repo_root / "results" / "model-provenance.json"
    adapter = adapters.materialize(repo_root, provenance, spec["id"])
    runtime = spec["runtime"]
    if runtime == "python":
        command = [str(bench_root / spec["venv"] / "bin" / "python"), str(adapter)]
    elif runtime == "node":
        command = [str(bench_root / spec["node"]), str(adapter)]
    elif runtime == "python-isolated":
        command = [sys.executable, "-I", "-S", str(adapter)]
    else:
        raise ValueError(f"unknown runtime {runtime}")
    if spec.get("cpu_affinity") and shutil.which("taskset"):  # Linux only; other hosts run unpinned
        command = ["taskset", "-c", spec["cpu_affinity"]] + command
    env = {}
    for key, value in spec.get("env", {}).items():
        env[key] = str(bench_root / value) if ("PATH" in key or key.endswith("_DIR")) else value
    for key in spec.get("env_required", []):
        if not os.environ.get(key):
            raise SystemExit(f"{spec['id']}: environment variable {key} is not set")
        env[key] = os.environ[key]
    return command, env


def cmd_invoke(args) -> None:
    out = Path(args.out)
    events = [json.loads(line) for line in (out / "events.jsonl").read_text().splitlines() if line.strip()]
    bench_root = Path(args.bench_root)
    if args.limit:
        events = events[:args.limit]
    for spec in model_specs(bench_root, args.models.split(",")):
        command, env = build_command(spec, bench_root, ROOT)
        env = {**env, "JEV_ARENA": "1"}
        started = time.time()
        errors = invoke.run_sharded(command, env, events, out / f"responses-{spec['id']}.jsonl", spec["timeout_seconds"],
                                    args.shards or spec["shards"])
        print(f"{spec['id']}: {len(events)} events, {errors} errors, {time.time() - started:.0f}s")


def cmd_settle(args) -> None:
    config = policy.load_config()
    margins = policy.load_margins(config=config)
    out = Path(args.out)
    meta = json.loads((out / "meta.json").read_text())
    planned = {"round_id": meta["round_id"], "start_ts": meta["start_ts"], "input_sha256": meta["input_sha256"],
               "plan": json.loads((out / "plan.json").read_text()), "market": json.loads((out / "market.json").read_text())}
    ids = [item["id"] for item in planned["plan"]]
    responses, response_hashes = {}, {}
    for path in sorted(out.glob("responses-*.jsonl")):
        model_id = path.stem[len("responses-"):]
        if ".s" in model_id and model_id.rsplit(".s", 1)[1].isdigit():
            continue  # shard part
        rows = {row["id"]: row for row in invoke.read_rows(path)}
        if set(rows) != set(ids):
            print(f"skip {model_id}: {len(rows)} of {len(ids)} events answered")
            continue
        responses[model_id] = rows
        response_hashes[model_id] = sha256_file(path)
    if not responses:
        raise SystemExit("no complete model response files")
    settled = rnd.settle_round(config, margins, planned, responses)
    record = settled["record"]
    record.update({"mode": args.mode, "track": "A", "response_sha256": response_hashes,
                   "config_sha256": sha256_file(policy.CONFIG_PATH), "flat_margins_sha256": sha256_file(ROOT / config["flat_rule"]["margins_file"]),
                   "data": {"source": meta["source"], "series_revisions": meta["series_revisions"]},
                   "generated_at_us": int(time.time() * 1_000_000)})
    if args.mode == "replay":
        record["note"] = ("Historical replay on Warehouse candles (Binance USDT perpetual proxy). Diagnostic only: a model may have "
                          "seen these dates in training, and the daily context uses the latest series revision.")
    results = Path(args.results)
    journal_dir = results / f"{record['round_id']}.journals"
    journal_dir.mkdir(parents=True, exist_ok=True)
    record["journal_sha256"] = {}
    for model_id, rows in settled["journals"].items():
        raw = "".join(json.dumps(r, sort_keys=True, allow_nan=False) + "\n" for r in rows).encode()
        with gzip.GzipFile(journal_dir / f"{model_id}.jsonl.gz", "wb", mtime=0) as handle:
            handle.write(raw)
        record["journal_sha256"][model_id] = hashlib.sha256(raw).hexdigest()
    record["sha256"] = rnd.record_hash(record)
    write_json(results / f"{record['round_id']}.json", record)
    print(f"{record['round_id']}: {len(record['models'])} models; ranking: " +
          ", ".join(f"{r['id']} {r['return_pct']:+.2f}%" for r in record["ranking"]))


def main(argv=None) -> None:
    parser = argparse.ArgumentParser(prog="arena", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    prep = sub.add_parser("prepare")
    prep.add_argument("--week", required=True, help="Monday of the round, YYYY-MM-DD")
    prep.add_argument("--root", type=Path, default=Path("/mnt/second/trender/backtests/data"))
    prep.add_argument("--series-dir", type=Path, default=Path("/mnt/second/warehouse/daily-series"))
    prep.add_argument("--source", choices=sorted(data.SOURCES), default="legacy")
    prep.add_argument("--out", type=Path, required=True)
    prep.set_defaults(func=cmd_prepare)
    prepb = sub.add_parser("prepare-b")
    prepb.add_argument("--src", type=Path, required=True, help="state dir of a prepared track A round")
    prepb.add_argument("--extras", type=Path, required=True)
    prepb.add_argument("--variant", required=True)
    prepb.add_argument("--out", type=Path, required=True)
    prepb.set_defaults(func=cmd_prepare_b)
    inv = sub.add_parser("invoke")
    inv.add_argument("--out", type=Path, required=True)
    inv.add_argument("--bench-root", type=Path, default=Path("/mnt/second/jev-bots-bench"))
    inv.add_argument("--models", required=True)
    inv.add_argument("--shards", type=int, default=0)
    inv.add_argument("--limit", type=int, default=0, help="first N events only (smoke test)")
    inv.set_defaults(func=cmd_invoke)
    settle = sub.add_parser("settle")
    settle.add_argument("--out", type=Path, required=True)
    settle.add_argument("--results", type=Path, default=ROOT / "results" / "rounds")
    settle.add_argument("--mode", choices=("replay", "live"), default="replay")
    settle.set_defaults(func=cmd_settle)
    args = parser.parse_args(argv)
    args.func(args)


if __name__ == "__main__":
    main()
