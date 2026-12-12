"""Model-facing state text of the arena (track A): hourly returns of one coin plus daily market context.

The coin is never named. The text uses only candles that are closed at the decision time.
"""
from __future__ import annotations

import hashlib
import math

from .data import HOUR, sessions_before

TRACK_A_INTRO = ("Classify whether the next one-hour return is up or down. "
                 "Use only these completed hourly candles, expressed as relative returns.")


def decision_closes(bars: dict, decision_ts: int, count: int) -> list[float]:
    """Closes of the `count` hourly bars that end at decision_ts, oldest first. Raises on a missing hour."""
    closes = []
    for index in range(count, 0, -1):
        bar = bars.get(decision_ts - index * HOUR)
        if bar is None:
            raise KeyError(f"missing hourly bar {decision_ts - index * HOUR}")
        closes.append(bar["close"])
    return closes


def _stdev(values: list[float]) -> float:
    mean = sum(values) / len(values)
    return math.sqrt(sum((v - mean) ** 2 for v in values) / (len(values) - 1))


def context_text(series_map: dict, day: str) -> str:
    """Daily context from sessions before `day`. A series with too little history is skipped, never invented."""
    parts = []
    spx = sessions_before(series_map.get("cboe:SPX", []), day, 6)
    if len(spx) == 6:
        parts.append(f"S&P 500 1-day return {spx[-1][1] / spx[-2][1] - 1:+.4f}, 5-day return {spx[-1][1] / spx[0][1] - 1:+.4f}")
    vix = sessions_before(series_map.get("cboe:VIX", []), day, 6)
    if len(vix) == 6:
        parts.append(f"VIX level {vix[-1][1]:.2f}, 1-day change {vix[-1][1] - vix[-2][1]:+.2f}, 5-day change {vix[-1][1] - vix[0][1]:+.2f}")
    dgs = sessions_before(series_map.get("fred:DGS10", []), day, 6)
    if len(dgs) == 6:
        parts.append(f"10-year Treasury yield {dgs[-1][1]:.2f} percent, 5-day change {dgs[-1][1] - dgs[0][1]:+.2f} points")
    if not parts:
        return ""
    return " Daily market context from the last closed sessions: " + "; ".join(parts) + "."


def build_state_a(closes: list[float], context: str = "") -> str:
    """`closes` are 169 hourly closes, oldest first (168 hourly returns)."""
    if len(closes) != 169:
        raise ValueError("169 closes needed")
    log_returns = [math.log(b / a) for a, b in zip(closes[:-1], closes[1:])]
    r1 = closes[-1] / closes[-2] - 1
    r24 = closes[-1] / closes[-25] - 1
    r168 = closes[-1] / closes[0] - 1
    vol24 = _stdev(log_returns[-24:])
    vol168 = _stdev(log_returns)
    return (f"{TRACK_A_INTRO} Trailing 1-hour return: {r1:+.6f}; trailing 24-hour return: {r24:+.6f}; "
            f"trailing 168-hour return: {r168:+.6f}; 24-hour hourly log-return volatility: {vol24:.6f}; "
            f"168-hour hourly log-return volatility: {vol168:.6f}. "
            "Hourly log returns of the last 24 hours oldest to newest: "
            + ", ".join(f"{v:+.6f}" for v in log_returns[-24:]) + "." + context)


def input_hash(states: list[str]) -> str:
    digest = hashlib.sha256()
    for state in states:
        digest.update(state.encode("utf-8"))
        digest.update(b"\n")
    return digest.hexdigest()
