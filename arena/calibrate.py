"""Freeze the per-model flat margins from the published historical response streams.

    python3 arena/calibrate.py            # writes arena/flat-margins.json
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from arena.policy import ROOT, calibrate, load_config  # noqa: E402


def main() -> None:
    config = load_config()
    files = {p.stem: p for p in sorted((ROOT / "results" / "responses").glob("*.jsonl"))}
    out = calibrate(files, config["flat_rule"]["quantile"])
    target = ROOT / config["flat_rule"]["margins_file"]
    target.write_text(json.dumps(out, indent=2) + "\n")
    for model, item in out["models"].items():
        print(f"{model}: margin {item['margin']} from {item['n']} answers")
    print("no probabilities, never flat on confidence:", sorted(set(files) - set(out["models"])))


if __name__ == "__main__":
    main()
