#!/usr/bin/env python3
"""Build the static dashboard from the checked-in aggregate benchmark data."""

from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "site"
OUTPUT = SOURCE / "dist"
SUMMARY = ROOT / "results" / "summary.json"
INVENTORY = ROOT / "benchmark" / "models.json"


VARIANT_SUFFIX = {"D", "S1", "S2", "S3", "SALL", "N", "FULL"}


def arena_rounds(names: dict) -> dict:
    """Public view of the arena rounds in results/rounds: one entry per round record, variants of one week grouped.

    Track B inputs are never published, only their hashes; the record already carries them."""
    rounds = []
    for path in sorted((ROOT / "results" / "rounds").glob("*.json")):
        record = json.loads(path.read_text())
        round_id = record["round_id"]
        week = round_id[: round_id.index("-W") + 4]
        variant = round_id[len(week) + 1:] or "A"
        rows = []
        for model in record["models"]:
            account = model["account"]
            rows.append({"id": model["id"], "name": names.get(model["id"], model["id"]), "kind": "model",
                         "return_pct": account["return_pct"], "max_drawdown_pct": account["max_drawdown_pct"], "trades": account["trades"],
                         "accuracy": model.get("accuracy"), "brier": model.get("brier"),
                         "decisions": model["decisions"], "latency_ms_p50": model.get("latency_ms_p50"),
                         "curve": [round(v) for v in account["curve_usd"]],
                         "pairs": {p: v["return_pct"] for p, v in model["per_pair"].items()}})
        for base in record["baselines"]:
            account = base["account"]
            rows.append({"id": base["id"], "name": base["id"], "kind": "baseline", "return_pct": account["return_pct"],
                         "max_drawdown_pct": account["max_drawdown_pct"], "trades": account["trades"],
                         "curve": [round(v) for v in account["curve_usd"]],
                         "pairs": {p: v["return_pct"] for p, v in base["per_pair"].items()}})
        rounds.append({"round_id": round_id, "week": week, "variant": variant, "mode": record["mode"], "track": record["track"],
                       "config_version": record["config_version"], "start_us": record["window"]["start_us"],
                       "exit_us": record["window"]["exit_us"], "pairs": record["window"]["pairs"],
                       "decisions_per_pair": record["window"]["decisions_per_pair"], "slot_usd": record["window"]["slot_usd"],
                       "input_sha256": record["input_sha256"], "record_sha256": record["sha256"], "note": record["note"], "rows": rows})
    return {"schema_version": 1, "rounds": rounds}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=OUTPUT, help="output directory for static assets")
    output = parser.parse_args().output.resolve()
    data = json.loads(SUMMARY.read_text())
    if data.get("schema_version") != 1 or not isinstance(data.get("models"), list) or not isinstance(data.get("runs"), list):
        raise ValueError("results/summary.json is missing required benchmark fields")
    inventory = json.loads(INVENTORY.read_text())["models"]
    expected_ids = {model["id"] for model in inventory}
    published_ids = {model["id"] for model in data["models"]}
    if len(data["models"]) != len(inventory) or published_ids != expected_ids:
        raise ValueError("published model catalog differs from benchmark inventory")
    output.mkdir(parents=True, exist_ok=True)
    for name in ("index.html", "styles.css", "app.js"):
        shutil.copy2(SOURCE / name, output / name)
    ignore_file = ".vercelignore" if output == OUTPUT else ".assetsignore"
    shutil.copy2(SOURCE / ignore_file, output / ignore_file)
    (output / "data").mkdir(exist_ok=True)
    shutil.copy2(SUMMARY, output / "data" / "summary.json")
    names = {model["id"]: model["name"] for model in data["models"]}
    names.update({"kairos": "Kairos (DMind)", "gpt_6_luna_decisions": "GPT-6 Luna Decisions", "microsoft_decision_1_1": "Microsoft Decision 1.1"})
    arena = arena_rounds(names)
    (output / "data" / "rounds.json").write_text(json.dumps(arena, separators=(",", ":")) + "\n")
    layered = SOURCE / "data" / "v2.json"  # layered benchmark v2 panels, written by benchmark/v2.py eval --site
    if layered.exists():
        shutil.copy2(layered, output / "data" / "v2.json")
    shutil.copy2(ROOT / "VERSION", output / "version.txt")
    print(f"Built {output} with {len(data['runs'])} measured rows, {len(data['models'])} catalog entries and {len(arena['rounds'])} arena rounds")


if __name__ == "__main__":
    main()
