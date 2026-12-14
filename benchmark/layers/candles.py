#!/usr/bin/env python3
"""Candles layer (weekly v2): blind, relative text from 1m candles aggregated to 1h/4h/1d/1w.

Two steps:
  prepare  (server1, needs pyarrow): 1m parquet -> complete hourly bars, one CSV per pair.
  build    (anywhere, stdlib only): settlements + hourly CSV -> candles.jsonl + coverage.json.

Point in time: a bar is used only if its end <= asof. Text has no pair, date or price level.
"""
import argparse
import csv
import json
import math
import random
import statistics
import sys
from datetime import datetime, timezone
from pathlib import Path

H = 3600
D = 86400
W = 7 * D
MONDAY0 = 4 * D  # 1970-01-05 00:00 UTC, a Monday: origin of weekly bars


# ---------------------------------------------------------------- aggregation

def minutes_to_hours(rows):
    """rows: iterable of (ts, o, h, l, c, v) minutes. Returns ({hour_start: bar}, stats).

    Only hours with all 60 aligned minutes survive. Duplicate or unaligned minutes are dropped and counted.
    """
    seen = set()
    hours = {}
    dup = unaligned = 0
    for ts, o, h, l, c, v in rows:
        ts = int(ts)
        if ts % 60:
            unaligned += 1
            continue
        if ts in seen:
            dup += 1
            continue
        seen.add(ts)
        hs = ts - ts % H
        b = hours.get(hs)
        if b is None:
            hours[hs] = [1, ts, ts, o, c, h, l, v]
        else:
            b[0] += 1
            if ts < b[1]:
                b[1], b[3] = ts, o
            if ts > b[2]:
                b[2], b[4] = ts, c
            b[5] = max(b[5], h)
            b[6] = min(b[6], l)
            b[7] += v
    out = {hs: (b[3], b[5], b[6], b[4], b[7]) for hs, b in hours.items() if b[0] == 60}
    return out, {"dup": dup, "unaligned": unaligned, "hours_incomplete": len(hours) - len(out)}


def agg(hourly, lo, asof, size, origin=0):
    """Complete bars of length size (s), aligned to origin, with start >= lo and end <= asof.

    A bar needs every one of its hourly bars. Returns {bar_start: (o, h, l, c, v)}. Reads no hour >= asof.
    """
    k = size // H
    first = lo + ((origin - lo) % size)
    out = {}
    t = first
    while t + size <= asof:
        bars = [hourly.get(t + i * H) for i in range(k)]
        if all(b is not None for b in bars):
            out[t] = (bars[0][0], max(b[1] for b in bars), min(b[2] for b in bars), bars[-1][3], sum(b[4] for b in bars))
        t += size
    return out


# ---------------------------------------------------------------- formatting

def sig3(x):
    """3 significant digits, fixed notation, 0..3 decimals."""
    if x == 0 or not math.isfinite(x):
        return "0.00" if x == 0 else "nan"
    d = max(0, min(3, 2 - math.floor(math.log10(abs(x)))))
    r = round(x, d)
    if r != 0:
        d = max(0, min(3, 2 - math.floor(math.log10(abs(r)))))
        r = round(x, d)
    if r == 0:
        return "0.00"
    return f"{r:.{d}f}"


def pct(x):
    s = sig3(x * 100)
    return ("+" if not s.startswith("-") else "") + s + "%"


def unsigned_pct(x):
    return sig3(x * 100) + "%"


def signed(x):
    s = sig3(x)
    return ("+" if not s.startswith("-") else "") + s


# ---------------------------------------------------------------- metrics

def log_returns(bars, size, lo, hi):
    """Log returns of consecutive bars whose start is in [lo, hi). Skips gaps. Returns (list, expected_count)."""
    out = []
    t = lo
    while t < hi:
        a, b = bars.get(t - size), bars.get(t)
        if a and b and a[3] > 0 and b[3] > 0:
            out.append(math.log(b[3] / a[3]))
        t += size
    return out, (hi - lo) // size


def vol_pair(bars, size, asof, recent_s):
    full, nfull = log_returns(bars, size, asof - 28 * D, asof)
    rec, nrec = log_returns(bars, size, asof - recent_s, asof)
    if len(full) < 0.8 * nfull or len(rec) < 0.8 * nrec or len(full) < 3 or len(rec) < 3:
        return None
    sf, sr = statistics.stdev(full), statistics.stdev(rec)
    if sf <= 0:
        return None
    return sf, sr / sf


def rsi14(closes):
    if len(closes) < 15:
        return None
    ch = [b - a for a, b in zip(closes, closes[1:])]
    gain = sum(max(c, 0) for c in ch[:14]) / 14
    loss = sum(max(-c, 0) for c in ch[:14]) / 14
    for c in ch[14:]:
        gain = (gain * 13 + max(c, 0)) / 14
        loss = (loss * 13 + max(-c, 0)) / 14
    if loss == 0:
        return 100.0 if gain > 0 else 50.0
    return 100 - 100 / (1 + gain / loss)


def dense_closes(bars, size, asof, n):
    """Last n+0 closes ending at the bar that closes at asof; None if any is missing."""
    ts = [asof - size * (n - i) for i in range(n)]
    cl = [bars.get(t) for t in ts]
    if any(c is None for c in cl):
        return None
    return [c[3] for c in cl]


def seq_returns(bars, size, asof, n):
    cl = dense_closes(bars, size, asof, n + 1)
    if cl is None:
        return None
    return [b / a - 1 for a, b in zip(cl, cl[1:])]


def build_text(hourly, asof):
    """Return (text, info) built only from hourly bars that end <= asof. text is None if the core is missing."""
    lo = asof - 62 * D
    h1 = agg(hourly, lo, asof, H)
    h4 = agg(hourly, lo, asof, 4 * H)
    d1 = agg(hourly, lo, asof, D)
    w1 = agg(hourly, lo, asof, W, MONDAY0)
    lines, missing = [], []

    def close_at(t):
        b = h1.get(t - H)
        return b[3] if b else None

    last = close_at(asof)
    if last is None:
        return None, {"reason": "no last bar"}

    # returns
    parts = []
    for label, hrs in (("24h", 24), ("72h", 72), ("7d", 168), ("28d", 672)):
        p = close_at(asof - hrs * H)
        if p:
            parts.append(f"{label} {pct(last / p - 1)}")
        else:
            missing.append("ret" + label)
    if len(parts) < 4:
        return None, {"reason": "core returns missing", "missing": missing}
    lines.append("Returns: " + ", ".join(parts))

    # realized vol
    for name, bars, size, rec_s, rec_lbl in (("1h", h1, H, D, "24h"), ("4h", h4, 4 * H, 7 * D, "7d"), ("1d", d1, D, 7 * D, "7d")):
        v = vol_pair(bars, size, asof, rec_s)
        if v:
            lines.append(f"{name} realized vol (28d): {unsigned_pct(v[0])} per bar; last {rec_lbl} vs 28d ratio: {sig3(v[1])}")
        else:
            missing.append("vol" + name)

    # range position and distance from mean (hourly closes, highs, lows)
    def window(days):
        return [h1[t] for t in range(asof - days * D, asof, H) if t in h1]

    rng, dist = [], []
    for days in (7, 28):
        w = window(days)
        if len(w) >= 0.9 * days * 24:
            hi, lw = max(b[1] for b in w), min(b[2] for b in w)
            if hi > lw:
                rng.append(f"{days}d {sig3((last - lw) / (hi - lw))}")
            dist.append(f"{days}d {pct(last / (sum(b[3] for b in w) / len(w)) - 1)}")
        else:
            missing.append(f"window{days}d")
    if rng:
        lines.append("Position in range (0 = low, 1 = high): " + ", ".join(rng))
    if dist:
        lines.append("Distance from mean close: " + ", ".join(dist))

    # 28d max drawdown on hourly closes
    w = window(28)
    if len(w) >= 0.9 * 672:
        peak, mdd = 0.0, 0.0
        for b in w:
            peak = max(peak, b[3])
            mdd = max(mdd, (peak - b[3]) / peak)
        lines.append(f"28d max drawdown: {'-' if mdd else ''}{unsigned_pct(mdd)}")
    else:
        missing.append("drawdown")

    # fraction of up bars over 28d
    ups = []
    for name, bars, size in (("4h", h4, 4 * H), ("1d", d1, D)):
        bs = [bars[t] for t in range(asof - 28 * D, asof, size) if t in bars]
        if len(bs) >= 0.8 * (28 * D // size):
            ups.append(f"{name} {unsigned_pct(sum(b[3] > b[0] for b in bs) / len(bs))}")
        else:
            missing.append("up" + name)
    if ups:
        lines.append("Up bars share (28d): " + ", ".join(ups))

    # RSI14 with fixed lookback so the value is a pure function of the last bars
    for name, bars, size, n in (("4h", h4, 4 * H, 90), ("1d", d1, D, 30)):
        cl = dense_closes(bars, size, asof, n)
        r = rsi14(cl) if cl else None
        if r is None:
            missing.append("rsi" + name)
        else:
            lines.append(f"{name} RSI14: {r:.1f}")

    # volume of the last 24h vs the previous 28 days (rolling 24h windows aligned to asof)
    def vol24(end):
        hs = [hourly.get(t) for t in range(end - D, end, H)]
        return None if any(b is None for b in hs) else sum(b[4] for b in hs)

    v0 = vol24(asof)
    base = [x for x in (vol24(asof - k * D) for k in range(1, 29)) if x is not None]
    if v0 is not None and len(base) >= 20 and statistics.pstdev(base) > 0:
        z = (v0 - statistics.fmean(base)) / statistics.stdev(base)
        lines.append(f"24h volume z-score vs previous 28d: {signed(z)}")
    else:
        missing.append("volz")

    # return sequences
    r6 = seq_returns(d1, D, asof, 6)
    if r6:
        lines.append("Last 6 daily returns, oldest to newest: " + ", ".join(pct(x) for x in r6))
    else:
        missing.append("daily6")
    r12 = seq_returns(h4, 4 * H, asof, 12)
    if r12:
        lines.append("Last 12 4h returns, oldest to newest: " + ", ".join(pct(x) for x in r12))
    else:
        missing.append("h4x12")
    rw = None
    for n in (4, 3, 2):
        rw = seq_returns(w1, W, asof - (asof - MONDAY0) % W, n)
        if rw:
            break
    if rw:
        lines.append(f"Last {len(rw)} weekly returns, oldest to newest: " + ", ".join(pct(x) for x in rw))
    else:
        missing.append("weekly")

    text = "\n".join(lines)
    if len(text) > 1200:
        raise ValueError(f"text too long: {len(text)}")
    return text, {"lines": len(lines), "missing": missing}


# ---------------------------------------------------------------- IO

def months(first="2023-01", last="2026-03"):
    y, m = map(int, first.split("-"))
    ye, me = map(int, last.split("-"))
    while (y, m) <= (ye, me):
        yield f"{y:04d}-{m:02d}"
        m += 1
        if m > 12:
            y, m = y + 1, 1


def prepare(root, out_dir, pairs):
    import pyarrow.parquet as pq  # server1 only

    out_dir.mkdir(parents=True, exist_ok=True)
    for pair in pairs:
        stats = {"dup": 0, "unaligned": 0, "hours_incomplete": 0, "files": 0}
        allh = {}
        for mo in months():
            p = root / pair / "klines_1m" / f"{mo}.parquet"
            if not p.is_file():
                continue
            stats["files"] += 1
            t = pq.read_table(p, columns=["timestamp", "open", "high", "low", "close", "volume"])
            cols = [t[n].to_pylist() for n in ("timestamp", "open", "high", "low", "close", "volume")]
            hrs, st = minutes_to_hours(zip(*cols))
            allh.update(hrs)
            for k in ("dup", "unaligned", "hours_incomplete"):
                stats[k] += st[k]
        with open(out_dir / f"{pair}.1h.csv", "w", newline="") as f:
            w = csv.writer(f)
            for hs in sorted(allh):
                w.writerow([hs] + [repr(float(x)) for x in allh[hs]])
        stats["hours"] = len(allh)
        print(pair, json.dumps(stats), flush=True)


def load_hourly(path):
    d = {}
    with open(path) as f:
        for r in csv.reader(f):
            d[int(r[0])] = tuple(float(x) for x in r[1:])
    return d


def build(settlements, hourly_dir, out, cov):
    ids = [json.loads(l) for l in open(settlements) if l.strip()]
    cache, rows, missing_ids, notes = {}, [], [], {}
    for s in ids:  # only id, pair, asof are read: never the outcome fields
        pair, asof = s["pair"], int(datetime.fromisoformat(s["asof"].replace("Z", "+00:00")).timestamp())
        if pair not in cache:
            p = Path(hourly_dir) / f"{pair}.1h.csv"
            cache[pair] = load_hourly(p) if p.is_file() else {}
        text, info = build_text(cache[pair], asof) if cache[pair] else (None, {"reason": "no data"})
        if text is None:
            missing_ids.append(s["id"])
            notes[info.get("reason", "?")] = notes.get(info.get("reason", "?"), 0) + 1
            continue
        for m in info["missing"]:
            notes["lines_missing:" + m] = notes.get("lines_missing:" + m, 0) + 1
        rows.append({"id": s["id"], "text": text, "meta": {"n_lines": info["lines"], "missing": info["missing"]}})
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(out, "w") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    demo = {s["id"] for s in ids if s["asof"] >= "2025-03-01"}
    got = {r["id"] for r in rows}
    cover = {"rows": len(rows), "ids_total": len(ids), "missing_ids_sample": missing_ids[:20],
             "notes": {"missing_total": len(missing_ids), "demo_window_ids": len(demo),
                       "demo_window_rows": len(demo & got), **notes}}
    Path(cov).write_text(json.dumps(cover, indent=1) + "\n")
    print(json.dumps(cover))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("prepare")
    p.add_argument("--root", required=True)
    p.add_argument("--out-dir", required=True)
    p.add_argument("--pairs", nargs="+", required=True)
    b = sub.add_parser("build")
    b.add_argument("--settlements", required=True)
    b.add_argument("--hourly-dir", required=True)
    b.add_argument("--out", required=True)
    b.add_argument("--coverage", required=True)
    a = ap.parse_args(argv)
    if a.cmd == "prepare":
        prepare(Path(a.root), Path(a.out_dir), a.pairs)
    else:
        build(a.settlements, a.hourly_dir, a.out, a.coverage)


if __name__ == "__main__":
    main()
