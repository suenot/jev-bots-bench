"""Market data readers for the arena: hourly bars from Warehouse 1-minute candles and daily series revisions.

Times are integer seconds since the epoch here (Warehouse parquet stores seconds); the arena journal uses microseconds
(`*_us`). `pyarrow` is imported only by `read_minutes`, which runs on server1.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

HOUR = 3600
UTC = timezone.utc
# Layouts under <root>/<PAIR>/klines_1m/: "legacy" is the monthly Binance perpetual proxy used by the weekly benchmark.
SOURCES = {"legacy": "", "binance_futures": "binance_futures"}


def month_names(start_ts: int, end_ts: int) -> list[str]:
    """Calendar months (YYYY-MM) touched by [start_ts, end_ts)."""
    out, cursor = [], datetime.fromtimestamp(start_ts, UTC).replace(day=1, hour=0, minute=0, second=0)
    last = datetime.fromtimestamp(end_ts - 1, UTC)
    while (cursor.year, cursor.month) <= (last.year, last.month):
        out.append(cursor.strftime("%Y-%m"))
        cursor = cursor.replace(year=cursor.year + (cursor.month == 12), month=cursor.month % 12 + 1)
    return out


def read_minutes(root: Path, pair: str, start_ts: int, end_ts: int, source: str = "legacy") -> list[tuple]:
    """Rows (ts, open, high, low, close, volume) with start_ts <= ts < end_ts, from the monthly parquet files."""
    import pyarrow.parquet as pq

    directory = Path(root) / pair / "klines_1m" / SOURCES[source]
    rows = []
    for month in month_names(start_ts, end_ts):
        path = directory / f"{month}.parquet"
        if not path.is_file():
            continue
        table = pq.read_table(path, columns=["timestamp", "open", "high", "low", "close", "volume"])
        cols = [table[name].to_pylist() for name in ("timestamp", "open", "high", "low", "close", "volume")]
        for ts, op, hi, lo, cl, vol in zip(*cols):
            if start_ts <= int(ts) < end_ts:
                rows.append((int(ts), float(op), float(hi), float(lo), float(cl), float(vol)))
    return rows


def hourly_bars(minutes: list[tuple]) -> dict[int, dict]:
    """Complete UTC hours only: exactly 60 distinct minutes. Duplicate minutes are rejected, never merged."""
    by_hour: dict[int, dict[int, tuple]] = {}
    for row in minutes:
        ts = row[0]
        if ts % 60:
            raise ValueError(f"unaligned minute {ts}")
        slot = by_hour.setdefault(ts - ts % HOUR, {})
        if ts in slot:
            raise ValueError(f"duplicate minute {ts}")
        slot[ts] = row
    bars = {}
    for hour, slot in by_hour.items():
        if len(slot) != 60:
            continue
        ordered = [slot[hour + 60 * i] for i in range(60)]
        bars[hour] = {"open": ordered[0][1], "high": max(r[2] for r in ordered), "low": min(r[3] for r in ordered),
                      "close": ordered[-1][4], "volume": sum(r[5] for r in ordered)}
    return bars


def load_series(series_dir: Path, series_id: str) -> list[tuple]:
    """Daily observations (session_date, value) of the latest revision. `cboe:SPX` -> <dir>/cboe/SPX/latest.json."""
    provider, name = series_id.split(":", 1)
    base = Path(series_dir) / provider / name
    latest = json.loads((base / "latest.json").read_text())
    revision = json.loads((base / f"{latest['revision_sha256']}.json").read_text())
    if revision.get("schema_version") != "daily-series/1" or revision.get("series_id") != series_id:
        raise ValueError(f"unexpected revision for {series_id}")
    kind = revision.get("observation_kind")
    field = {"daily_scalar": "value", "daily_ohlc": "close"}.get(kind)
    if field is None:
        raise ValueError(f"{series_id}: unsupported observation kind {kind}")
    rows = [(item["session_date"], float(item[field])) for item in revision["observations"] if item.get(field) is not None]
    rows.sort()
    return rows


def sessions_before(series: list[tuple], day: str, count: int) -> list[tuple]:
    """The last `count` sessions strictly before UTC date `day` (a session of the decision day is not yet published)."""
    eligible = [row for row in series if row[0] < day]
    return eligible[-count:]
