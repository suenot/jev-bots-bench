"""Paper trading simulator of the arena: one pair, weights in {-1, 0, 1}, equal slot, fees and slippage per side.

Standard library only. Position k is chosen by decision k, entered at fill open F_k, held to F_{k+1}; the last
position is closed at F_n (the round exit). Switching long to short trades two units, so it pays twice the cost.
"""
from __future__ import annotations

import hashlib
import math


def simulate(weights: list[float], fills: list[float], slot: float, cost: float) -> dict:
    """weights: n decisions; fills: n + 1 opens (F_0..F_n, F_n is the exit). Returns the hourly curve and counts."""
    n = len(weights)
    if len(fills) != n + 1 or n == 0:
        raise ValueError("need n weights and n + 1 fills")
    if not all(math.isfinite(f) and f > 0 for f in fills):
        raise ValueError("fills must be positive and finite")
    equity, position, trades = float(slot), 0.0, 0
    curve = [equity]
    for k in range(n):
        weight = weights[k]
        turn = abs(weight - position)
        if turn > 0:
            equity -= equity * turn * cost
            trades += 1
        equity *= 1 + weight * (fills[k + 1] / fills[k] - 1)
        position = weight
        curve.append(equity)
    if position != 0:
        equity -= equity * abs(position) * cost
        trades += 1
        curve[-1] = equity
    return {"curve": curve, "final": equity, "trades": trades}


def max_drawdown_pct(curve: list[float]) -> float:
    peak, worst = curve[0], 0.0
    for value in curve:
        peak = max(peak, value)
        worst = max(worst, 1 - value / peak)
    return worst * 100


def account(pair_curves: list[list[float]]) -> list[float]:
    """Sum of the pair curves at each hour (pairs never borrow from each other)."""
    return [sum(values) for values in zip(*pair_curves)]


def realized_up(fills: list[float]) -> list[bool]:
    return [fills[k + 1] > fills[k] for k in range(len(fills) - 1)]


def baseline_weights(name: str, closes_by_decision: list[list[float]], pair: str, seed: str, momentum_hours: int) -> list[float]:
    """Baselines on the same causal inputs as the models. closes_by_decision[k] are the 169 closes of decision k."""
    n = len(closes_by_decision)
    if name == "hold":
        return [1.0] * n
    if name == "flat":
        return [0.0] * n
    if name == "momentum_24h":
        if momentum_hours != 24:
            raise ValueError("momentum_24h is fixed at 24 hours")
        return [1.0 if c[-1] / c[-1 - momentum_hours] - 1 > 0 else -1.0 for c in closes_by_decision]
    if name == "random":
        out = []
        for k in range(n):
            digest = hashlib.sha256(f"{seed}:{pair}:{k}".encode()).digest()
            out.append(1.0 if digest[0] % 2 == 0 else -1.0)
        return out
    raise ValueError(f"unknown baseline {name}")


def percentile(values: list[float], p: float):
    ordered = sorted(values)
    return ordered[math.ceil(p * len(ordered)) - 1] if ordered else None
