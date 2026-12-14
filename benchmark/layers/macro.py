"""Macro layer builder for weekly benchmark v2.

Inputs (local, read-only): Cboe SPX/VIX/VVIX daily CSVs, FRED DGS10 daily CSV,
and the CP-09 rule from control-panel-engine (pure function, bars 0..t only).

Point in time (asof = Monday 00:00 UTC):
  * Cboe session D is usable only if D < asof date (the session has closed).
  * FRED DGS10 value for day D appears the next business day, so D must be
    strictly before the weekday preceding the asof date (Monday -> up to Thursday).
  Caveat: US holidays are not modelled in that FRED lag (weekdays only).

Regime line (risk-on / risk-off), documented rules, first match wins:
  risk-off : VIX close >= 25, or (SPX below its 200-day average and VIX >= 20)
  risk-on  : SPX above its 50-day and 200-day averages and VIX < 20
  mixed    : everything else
  A rates note is added when the 10Y moved >= 25 bp over 20 sessions.

Text carries no dates, no index levels, no pair or ticker of the target coin.
"""
from __future__ import annotations

import argparse
import bisect
import csv
import json
import math
import os
import statistics
import sys
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

HERE = Path(__file__).resolve().parent
BENCH = HERE.parent.parent
DEF_CBOE = "/Users/suenot/projects/trading/control-panel/tmp/legacy-2026-12/data/cboe"
DEF_FRED = "/Users/suenot/projects/trading/control-panel/tmp/legacy-2026-12/data/fred/dgs10-20261130.csv"
DEF_ENGINE = "/Users/suenot/projects/trading/control-panel/control-panel-engine"
DEF_SETTLE = str(BENCH / "data/weekly-v1/settlements.jsonl")
DEF_OUT = str(BENCH / "data/weekly-v2/layers/macro.jsonl")
MAX_TEXT = 1200
WINDOW = 400  # fixed number of last sessions fed to CP-09 (same for any future data)
STATE_CAP = 40
STALE_DAYS = 10  # a series whose last usable bar is older than this is skipped


def _pd(s: str) -> date:
    for f in ("%m/%d/%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(s.strip(), f).date()
        except ValueError:
            pass
    raise ValueError(s)


class Data:
    """Sorted daily series. spx/vvix: date->close. vix: date->(o,h,l,c). dgs10: date->pct."""

    def __init__(self, spx, vix, vvix, dgs10):
        self.spx, self.vix, self.vvix, self.dgs10 = spx, vix, vvix, dgs10

    @classmethod
    def load(cls, cboe_dir: str, fred_csv: str) -> "Data":
        d = Path(cboe_dir)

        def one(sym):
            hits = sorted(d.glob(sym + "-*.csv"))
            if not hits:
                raise FileNotFoundError(sym)
            return hits[-1]

        spx, vix, vvix, dgs = {}, {}, {}, {}
        with one("SPX").open(newline="") as fh:
            for r in csv.DictReader(fh):
                spx[_pd(r["DATE"])] = float(r["SPX"])
        with one("VIX").open(newline="") as fh:
            for r in csv.DictReader(fh):
                vix[_pd(r["DATE"])] = (float(r["OPEN"]), float(r["HIGH"]), float(r["LOW"]), float(r["CLOSE"]))
        with one("VVIX").open(newline="") as fh:
            for r in csv.DictReader(fh):
                vvix[_pd(r["DATE"])] = float(r["VVIX"])
        with open(fred_csv, newline="") as fh:
            for r in csv.DictReader(fh):
                v = (r.get("DGS10") or "").strip()
                if v and v != ".":
                    dgs[_pd(r["observation_date"])] = float(v)
        return cls(spx, vix, vvix, dgs)


def prev_weekday(d: date) -> date:
    d -= timedelta(days=1)
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d


def _upto(series: Dict[date, object], cutoff_excl: date) -> List[Tuple[date, object]]:
    """Items with key < cutoff_excl, sorted. Everything later is never looked at."""
    return sorted((k, v) for k, v in series.items() if k < cutoff_excl)


# ---------- formatting ----------
def sig3(x: float) -> str:
    if x == 0 or abs(x) < 0.005:
        return "0"
    return ("%.3g" % x) if abs(x) < 1000 else "%d" % round(x)


def pct(x: float) -> str:
    """x is a fraction; signed percent, 3 significant digits."""
    v = x * 100.0
    s = sig3(v)
    return ("+" + s if v > 0 else s) + "%"


def signed(x: float, unit: str = "") -> str:
    s = sig3(x)
    return ("+" + s if x > 0 and s != "0" else s) + unit


def ordinal_pct(x: float) -> str:
    return "%d" % round(x)


# ---------- math ----------
def log_returns(closes: Sequence[float]) -> List[float]:
    return [math.log(closes[i] / closes[i - 1]) for i in range(1, len(closes))]


def realized_vol(closes: Sequence[float], n: int = 20) -> Optional[float]:
    """Annualised stdev of the last n daily log returns, in vol points (percent)."""
    if len(closes) < n + 1:
        return None
    r = log_returns(closes[-(n + 1):])
    return statistics.stdev(r) * math.sqrt(252) * 100.0


def percentile_rank(values: Sequence[float], x: float) -> float:
    """Share (0..100) of the values that are <= x."""
    return 100.0 * sum(1 for v in values if v <= x) / len(values)


def vix_bucket(v: float) -> str:
    if v < 15:
        return "below 15"
    if v < 20:
        return "15-20"
    if v < 25:
        return "20-25"
    if v < 35:
        return "25-35"
    return "above 35"


def _cp09(engine_dir: str):
    if engine_dir not in sys.path:
        sys.path.insert(0, engine_dir)
    from cp_engine.bars import Bar  # noqa
    from cp_engine.rules import cp09  # noqa
    return Bar, cp09


STATE_WORDS = {
    "approaching": "approaching",
    "at_level": "at the level",
    "confirmed": "confirmed",
    "invalidated": "invalidated",
    "inactive": "inactive",
    "missing_data": "not enough history",
}


def build_cp09(spx_items, vix_items, engine_dir):
    """CP-09 state at the last usable session, and sessions spent in that state (capped)."""
    Bar, cp09 = _cp09(engine_dir)
    vix = dict(vix_items)
    bars = []
    for d, c in spx_items:
        if d in vix:
            o, h, l, cl = vix[d]
            bars.append(Bar(d, o, h, l, cl, c))
    bars = bars[-WINDOW:]
    if len(bars) < 230:
        return None
    p = cp09.Prepared(bars, cp09.Params())
    t = len(bars) - 1
    res = cp09.evaluate(p, t)
    state = res["state"]
    n = 1
    while n < STATE_CAP and t - n >= 0 and cp09.evaluate(p, t - n)["state"] == state:
        n += 1
    return {"state": state, "side": res["side"], "sessions": n, "capped": n >= STATE_CAP}


def build_text(data: Data, asof: date, engine_dir: str = DEF_ENGINE) -> Optional[Tuple[str, dict]]:
    spx_items = _upto(data.spx, asof)
    vix_items = _upto(data.vix, asof)
    vvix_items = _upto(data.vvix, asof)
    fred_items = _upto(data.dgs10, prev_weekday(asof))
    if len(spx_items) < 253 or len(vix_items) < 253:
        return None
    last = spx_items[-1][0]
    if (asof - last).days > STALE_DAYS or (asof - vix_items[-1][0]).days > STALE_DAYS:
        return None
    sc = [v for _, v in spx_items]
    vc = [v[3] for _, v in vix_items]
    cur = sc[-1]

    def ret(n):
        return cur / sc[-1 - n] - 1.0

    ma50 = sum(sc[-50:]) / 50
    ma200 = sum(sc[-200:]) / 200
    rv20 = realized_vol(sc, 20)
    rv_hist = [realized_vol(sc[: len(sc) - k], 20) for k in range(0, 252)]
    rv_med = statistics.median(rv_hist)
    rv_ratio = rv20 / rv_med
    v = vc[-1]
    v1 = v / vc[-2] - 1.0
    v5 = v / vc[-6] - 1.0
    vpr = percentile_rank(vc[-252:], v)
    vp = v - rv20

    s = []
    s.append(
        "S&P 500: 1-day %s, 5-day %s, 20-day %s; %s vs 50-day average, %s vs 200-day average. "
        "20-day realized volatility %s of its 1-year median."
        % (pct(ret(1)), pct(ret(5)), pct(ret(20)), pct(cur / ma50 - 1), pct(cur / ma200 - 1), sig3(rv_ratio) + "x")
    )
    vtxt = "VIX in the %s bucket, 1-day change %s, 5-day change %s, percentile rank %s of 100 over the last 252 sessions." % (
        vix_bucket(v), pct(v1), pct(v5), ordinal_pct(vpr))
    s.append(vtxt)
    meta = {
        "last_session": last.isoformat(),
        "spx_ret_1d": round(ret(1), 5), "spx_ret_5d": round(ret(5), 5), "spx_ret_20d": round(ret(20), 5),
        "spx_vs_ma50": round(cur / ma50 - 1, 5), "spx_vs_ma200": round(cur / ma200 - 1, 5),
        "rv20": round(rv20, 3), "rv_vs_median": round(rv_ratio, 3),
        "vix_bucket": vix_bucket(v), "vix_pctile_252": round(vpr, 1),
    }
    vv = [x for _, x in vvix_items]
    if vvix_items and (asof - vvix_items[-1][0]).days <= STALE_DAYS and len(vv) >= 252:
        vvp = percentile_rank(vv[-252:], vv[-1])
        s.append("VVIX percentile rank %s of 100 over the last 252 sessions." % ordinal_pct(vvp))
        meta["vvix_pctile_252"] = round(vvp, 1)
    s.append("VIX minus 20-day realized S&P volatility (variance premium proxy): %s vol points." % signed(vp))
    meta["vix_minus_rv20"] = round(vp, 3)
    bp5 = bp20 = None
    if len(fred_items) >= 21 and (asof - fred_items[-1][0]).days <= STALE_DAYS + 2:
        y = [x for _, x in fred_items]
        bp5 = (y[-1] - y[-6]) * 100.0
        bp20 = (y[-1] - y[-21]) * 100.0
        s.append("US 10-year yield change: %s bp over 5 sessions, %s bp over 20 sessions." % (signed(bp5), signed(bp20)))
        meta["y10_bp5"], meta["y10_bp20"] = round(bp5, 1), round(bp20, 1)
    cp = build_cp09(spx_items, vix_items, engine_dir)
    if cp:
        if cp["side"] is None:
            sidetxt = "no side"
        else:
            trend = "S&P below its 200-day average" if cp["side"] == "bear" else "S&P above its 200-day average"
            sidetxt = "trend side %s (%s)" % (cp["side"], trend)
        s.append("CP-09 (VIX at 20 against the S&P trend): %s, %s, %s%d sessions in this state."
                 % (STATE_WORDS[cp["state"]], sidetxt, "at least " if cp["capped"] else "", cp["sessions"]))
        meta["cp09_state"], meta["cp09_side"], meta["cp09_sessions"] = cp["state"], cp["side"], cp["sessions"]
    # regime block
    if v >= 25 or (cur < ma200 and v >= 20):
        reg = "risk-off"
        why = "VIX %s" % ("at or above 25" if v >= 25 else "at or above 20 with the S&P below its 200-day average")
    elif cur > ma50 and cur > ma200 and v < 20:
        reg = "risk-on"
        why = "S&P above its 50-day and 200-day averages with VIX below 20"
    else:
        reg = "mixed"
        why = "neither the risk-on nor the risk-off rule holds"
    line = "Regime: %s (%s)." % (reg, why)
    if bp20 is not None and abs(bp20) >= 25:
        line += " Rates %s fast (10-year %s bp in 20 sessions)." % ("rising" if bp20 > 0 else "falling", signed(bp20))
    meta["regime"] = reg
    text = " ".join(s) + "\n" + line
    if len(text) > MAX_TEXT:
        raise ValueError("text too long: %d" % len(text))
    return text, meta


def main(argv=None):
    ap = argparse.ArgumentParser(description="Build macro layer rows for weekly-v2")
    ap.add_argument("--cboe-dir", default=DEF_CBOE)
    ap.add_argument("--fred", default=DEF_FRED)
    ap.add_argument("--engine-dir", default=DEF_ENGINE)
    ap.add_argument("--settlements", default=DEF_SETTLE)
    ap.add_argument("--out", default=DEF_OUT)
    a = ap.parse_args(argv)
    data = Data.load(a.cboe_dir, a.fred)
    ids = []
    with open(a.settlements) as fh:  # only id and asof are read; the outcome field is never touched
        for line in fh:
            r = json.loads(line)
            ids.append((r["id"], r["asof"]))
    cache: Dict[str, object] = {}
    rows, missing = [], []
    for id_, asof_s in ids:
        d = _pd(asof_s[:10])
        k = d.isoformat()
        if k not in cache:
            cache[k] = build_text(data, d, a.engine_dir)
        res = cache[k]
        if res is None:
            missing.append(id_)
            continue
        rows.append({"id": id_, "text": res[0], "meta": res[1]})
    os.makedirs(os.path.dirname(a.out), exist_ok=True)
    with open(a.out, "w") as fh:
        for r in rows:
            fh.write(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n")
    demo = [i for i, s in ids if s[:10] >= "2025-03-01"]
    miss_set = set(missing)
    cov = {
        "rows": len(rows), "ids_total": len(ids),
        "missing_ids_sample": missing[:20],
        "demo_window_ids": len(demo), "demo_window_missing": sum(1 for i in demo if i in miss_set),
        "max_text_len": max((len(r["text"]) for r in rows), default=0),
        "notes": "Cboe sessions < asof date; FRED DGS10 values < previous weekday of asof; FRED holidays not modelled; CP-09 on last 400 sessions.",
    }
    with open(a.out.replace(".jsonl", ".coverage.json"), "w") as fh:
        json.dump(cov, fh, indent=2)
    print(json.dumps(cov))


if __name__ == "__main__":
    main()
