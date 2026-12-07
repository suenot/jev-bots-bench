"""Decision policy of the weekly arena: pairs, slot size and the long / short / flat mapping.

Standard library only. Times are integer microseconds (`*_us`).
"""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = Path(__file__).resolve().parent / "config.json"
ACTIONS = ("long", "short", "flat")
WEIGHT = {"long": 1.0, "short": -1.0, "flat": 0.0}


def load_config(path: Path = CONFIG_PATH) -> dict:
    config = json.loads(Path(path).read_text())
    if config.get("schema_version") != "arena-config/1":
        raise ValueError("unknown arena config schema")
    pairs = config["pairs"]
    if not pairs or len(set(pairs)) != len(pairs) or not all(p.endswith("USDT") and p == p.upper() for p in pairs):
        raise ValueError("pairs must be unique upper-case USDT symbols")
    if config["start_equity_usd"] <= 0 or config["leverage"] != 1:
        raise ValueError("start equity must be positive and leverage 1")
    if tuple(config["actions"]) != ACTIONS:
        raise ValueError("actions must be long, short, flat")
    rule = config["flat_rule"]
    if not 0 < rule["quantile"] < 1 or not 0 <= rule["default_margin"] < 0.5:
        raise ValueError("invalid flat rule")
    return config


def slot_usd(config: dict) -> float:
    """Equal slot of the account for each pair; a pair never borrows from another."""
    return config["start_equity_usd"] / len(config["pairs"])


def load_margins(path: Path | None = None, config: dict | None = None) -> dict:
    config = config or load_config()
    path = Path(path) if path else ROOT / config["flat_rule"]["margins_file"]
    if not path.exists():
        return {}
    data = json.loads(path.read_text())
    return {model: float(item["margin"]) for model, item in data["models"].items()}


def margin_for(model_id: str, margins: dict, config: dict) -> float:
    return margins.get(model_id, config["flat_rule"]["default_margin"])


def decide(row: dict | None, margin: float, deadline_us: int = 3_600_000_000) -> dict:
    """Map one adapter answer to an action.

    `row` is an adapter answer after `benchmark.run.valid_decision`-style checks, or None when the adapter failed.
    Flat reasons: adapter_error, late, low_confidence. An answer without probabilities is long or short.
    """
    if row is None:
        return _out("flat", "adapter_error", None, None)
    latency_us = None
    if row.get("latency_us") is not None:
        latency_us = int(row["latency_us"])
    elif row.get("latency_ms") is not None:
        latency_us = int(round(float(row["latency_ms"]) * 1000))
    if latency_us is not None and latency_us > deadline_us:
        return _out("flat", "late", row.get("prob_up"), latency_us)
    prob_up = row.get("prob_up")
    if prob_up is None and isinstance(row.get("probabilities"), dict):
        prob_up = float(row["probabilities"]["up"])
    if prob_up is not None:
        prob_up = float(prob_up)
        if not math.isfinite(prob_up) or not 0 <= prob_up <= 1:
            return _out("flat", "adapter_error", None, latency_us)
        if abs(prob_up - 0.5) < margin:
            return _out("flat", "low_confidence", prob_up, latency_us)
        return _out("long" if prob_up > 0.5 else "short", "probability", prob_up, latency_us)
    prediction = row.get("prediction")
    if prediction in ("up", "down"):
        return _out("long" if prediction == "up" else "short", "prediction", None, latency_us)
    if row.get("target_weight") is not None:  # older adapters
        weight = float(row["target_weight"])
        if math.isfinite(weight) and 0 <= weight <= 1:
            return _out("long" if weight > 0.5 else "short", "target_weight", None, latency_us)
    return _out("flat", "adapter_error", None, latency_us)


def _out(action: str, reason: str, prob_up, latency_us) -> dict:
    return {"action": action, "weight": WEIGHT[action], "reason": reason, "prob_up": prob_up, "latency_us": latency_us}


def quantile_margin(prob_ups: list, quantile: float) -> float:
    """The quantile of |p_up - 0.5|: a margin that sends about `quantile` of the model's answers to flat."""
    distances = sorted(abs(float(p) - 0.5) for p in prob_ups)
    if not distances:
        raise ValueError("no probabilities")
    return distances[min(len(distances) - 1, int(quantile * len(distances)))]


def calibrate(response_files: dict, quantile: float) -> dict:
    """Margins per model from published historical response files (JSONL with probabilities).

    Models whose answers carry no probabilities are left out: they never go flat on confidence.
    """
    models = {}
    for model, path in sorted(response_files.items()):
        raw = Path(path).read_bytes()
        probs = []
        for line in raw.splitlines():
            row = json.loads(line)
            p = (row.get("probabilities") or {}).get("up", row.get("prob_up"))
            if p is not None:
                probs.append(float(p))
        if probs:
            models[model] = {"margin": round(quantile_margin(probs, quantile), 6), "n": len(probs), "source_sha256": hashlib.sha256(raw).hexdigest()}
    return {"schema_version": "arena-flat-margins/1", "quantile": quantile, "models": models}
