#!/usr/bin/env python3
"""News-event benchmark inputs (v3): one headline, one coin, decide Buy / Sell / Skip.

Protocol follows the public arena of a competing lab (headline in, entry on the first 1-minute bar 60 s after the
headline became available, fixed hold, 13 bp round-trip cost) so results are comparable in kind.

Point in time: the decision moment t0 is the time the headline entered the news database (ingested_at), never
the publication time. Every candle used in the text must be a COMPLETE bar whose close time is <= t0 (audited in
audit()). Outcomes use 1-minute bars of the same coin: entry = open of the first bar at or after t0+60 s,
exit = open of the first bar at or after entry+hold.

Variants (layers switched on one at a time, text carries no dates and no price levels):
  N0  headline, outlet kind, asset
  N1  N0 + this coin's 1h, 4h and 1d candles before t0
  N2  N1 + macro context (US ETFs as index proxies, Cboe VIX daily) before t0
"""
from __future__ import annotations
import argparse, bisect, csv, glob, json, math, os, statistics, sys
from datetime import datetime, timezone, timedelta
import pyarrow.parquet as pq

MAJORS = {"BTC","ETH","SOL","XRP","DOGE","BNB","ADA","TRX","LINK","DOT","UNI","BCH"}
HOLDS = {"15m": 900, "1h": 3600, "4h": 14400}
COST_BP = 13.0
MACRO = [("SPY","S&P 500 ETF"),("QQQ","Nasdaq 100 ETF"),("IWM","small caps ETF"),("TLT","long Treasuries ETF"),
         ("HYG","high-yield credit ETF"),("GLD","gold ETF"),("UUP","US dollar ETF"),("VIXY","VIX futures ETF")]

def ts(dt): return int(dt.timestamp())

def load_coin(coin, cdir):
    rows = []
    for f in sorted(glob.glob(os.path.join(cdir, f"{coin}USDT-2026-*.parquet"))):
        t = pq.read_table(f).to_pydict()
        rows += list(zip(t["timestamp"], t["open"], t["high"], t["low"], t["close"], t["volume"]))
    rows.sort()
    return rows  # (ts, o, h, l, c, v)

class Series:
    """1-minute bars; resample into complete bars of a given width, anchored at UTC midnight."""
    def __init__(self, rows):
        self.ts = [r[0] for r in rows]; self.rows = rows
    def first_at_or_after(self, t):
        i = bisect.bisect_left(self.ts, t)
        return self.rows[i] if i < len(self.ts) else None
    def bars(self, width, end, n):
        """Last n complete bars of 'width' seconds whose close time (start+width) <= end. Needs full minute coverage >= 80%."""
        last_start = ((end - width) // width) * width
        out = []
        s = last_start
        while len(out) < n and s > end - width * (n + 40):
            i = bisect.bisect_left(self.ts, s); j = bisect.bisect_left(self.ts, s + width)
            seg = self.rows[i:j]
            if len(seg) >= 0.8 * (width // 60):
                out.append((s, seg[0][1], max(x[2] for x in seg), min(x[3] for x in seg), seg[-1][4]))
            s -= width
        return list(reversed(out))

def pct(a, b): return (b / a - 1.0) * 100.0

def candle_text(series, t0):
    parts = []
    for name, width, n in (("1h", 3600, 8), ("4h", 14400, 6), ("1d", 86400, 7)):
        b = series.bars(width, t0, n)
        if len(b) < 3: return None, []
        rets = [pct(x[1], x[4]) for x in b]
        hi = max(x[2] for x in b); lo = min(x[3] for x in b); c = b[-1][4]
        pos = (c - lo) / (hi - lo) if hi > lo else 0.5
        parts.append(f"{name} bar returns, oldest to newest: " + ", ".join(f"{r:+.2f}%" for r in rets) +
                     f"; close sits at {pos*100:.0f}% of this window's range")
        for x in b: assert x[0] + width <= t0, "lookahead in candles"
    return "\n".join(parts), []

def macro_text(macro, vix, t0):
    lines = []
    for sym, label in MACRO:
        s = macro.get(sym)
        if not s: continue
        i = bisect.bisect_right(s.ts, t0 - 60) - 1   # bar that started at least 60 s before t0 is complete
        if i < 0: continue
        last = s.rows[i]
        if t0 - last[0] > 3 * 86400: continue
        def at(back):
            j = bisect.bisect_right(s.ts, last[0] - back) - 1
            return s.rows[j] if j >= 0 else None
        fresh = (t0 - last[0]) <= 900
        r = []
        # outside US hours the last 1h and 4h are thin after-hours prints: show only the 1d move then
        for nm, back in ((("1h", 3600), ("4h", 14400), ("1d", 86400)) if fresh else (("1d", 86400),)):
            p = at(back)
            if p: r.append(f"{nm} {pct(p[4], last[4]):+.2f}%")
        lines.append(f"{label}: " + ", ".join(r) + ("" if fresh else " (US market closed)"))
    # Cboe VIX: sessions strictly before the t0 date
    d0 = datetime.fromtimestamp(t0, timezone.utc).date()
    prior = [(d, c) for d, c in vix if d < d0]
    if len(prior) >= 6:
        c1 = prior[-1][1]; c5 = prior[-6][1]
        lines.append(f"VIX last close {c1:.1f}, 5-session change {c1-c5:+.1f}")
    return "\n".join(lines)

def load_vix(path):
    out = []
    for r in csv.DictReader(open(path)):
        d = datetime.strptime(r["DATE"], "%m/%d/%Y").date()
        out.append((d, float(r["CLOSE"])))
    return sorted(out)

def load_macro(mdir):
    out = {}
    for f in glob.glob(os.path.join(mdir, "*.json")):
        sym = os.path.basename(f)[:-5]
        res = json.load(open(f)).get("results") or []
        rows = [(r["t"] // 1000, r["o"], r["h"], r["l"], r["c"], r["v"]) for r in res]
        rows.sort()
        out[sym] = Series(rows)
    return out

def build(args):
    start = datetime.fromisoformat(args.start).replace(tzinfo=timezone.utc); end = start + timedelta(days=7)
    t_start, t_end = ts(start), ts(end)
    cdir = args.candles; coins = {c: Series(load_coin(c, cdir)) for c in MAJORS}
    macro = load_macro(args.macro); vix = load_vix(args.vix)
    hl = pq.read_table(args.headlines).to_pylist()
    seen = set(); events = []; skipped = {"no_coin": 0, "many_coins": 0, "dup": 0, "no_candles": 0, "no_price": 0, "late": 0}
    for r in sorted(hl, key=lambda r: r["ingested_at"]):
        t0 = ts(r["ingested_at"])
        if not (t_start <= t0 < t_end): continue
        cs = sorted(set(r["coins"] or []) & MAJORS)
        if not cs: skipped["no_coin"] += 1; continue
        if len(r["coins"]) > 3: skipped["many_coins"] += 1; continue
        if ts(r["ingested_at"]) - ts(r["published_at"]) > 3600: skipped["late"] += 1; continue
        for c in cs:
            key = (" ".join(r["headline"].lower().split()), c)
            if key in seen: skipped["dup"] += 1; continue
            seen.add(key)
            ser = coins[c]
            ent = ser.first_at_or_after(t0 + 60)
            if not ent or ent[0] - (t0 + 60) > 300: skipped["no_price"] += 1; continue
            ctext, _ = candle_text(ser, t0)
            if ctext is None: skipped["no_candles"] += 1; continue
            outc = {"entry_ts": ent[0], "entry": ent[1]}
            ok = True
            for h, sec in HOLDS.items():
                ex = ser.first_at_or_after(ent[0] + sec)
                if not ex or ex[0] - (ent[0] + sec) > 300: ok = False; break
                outc[f"gross_bp_{h}"] = round(pct(ent[1], ex[1]) * 100, 2)
            if not ok: skipped["no_price"] += 1; continue
            events.append({"id": f"w{len(events)+1:05d}", "t0": t0, "coin": c, "headline": " ".join(r["headline"].split()),
                           "source": r["source"], "news_type": r["news_type"], "ctext": ctext,
                           "mtext": macro_text(macro, vix, t0), "outcome": outc})
    return events, skipped

def render(ev, variant):
    head = f"Asset: {ev['coin']}\nOutlet: {ev['source']}\nHeadline: {ev['headline']}"
    if variant == "N0": return head
    if variant == "N1": return head + "\n\nThis coin before the headline:\n" + ev["ctext"]
    return head + "\n\nThis coin before the headline:\n" + ev["ctext"] + "\n\nMarkets before the headline:\n" + ev["mtext"]

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--start", default="2026-02-09")
    ap.add_argument("--headlines", default="data/news-v3/raw/katelabs-headlines.parquet")
    ap.add_argument("--candles", default="data/news-v3/candles")
    ap.add_argument("--macro", default="data/news-v3/macro-min")
    ap.add_argument("--vix", default="/Users/suenot/projects/trading/control-panel/tmp/legacy-2026-12/data/cboe/VIX-10a4decca1103ab5.csv")
    ap.add_argument("--out", default="data/news-v3/week-2026-02-09")
    a = ap.parse_args()
    ev, sk = build(a)
    os.makedirs(a.out, exist_ok=True)
    for v in ("N0", "N1", "N2"):
        with open(f"{a.out}/events-{v}.jsonl", "w") as f:
            for e in ev: f.write(json.dumps({"id": e["id"], "state": render(e, v)}, ensure_ascii=False) + "\n")
    with open(f"{a.out}/outcomes.jsonl", "w") as f:
        for e in ev: f.write(json.dumps({"id": e["id"], "t0": e["t0"], "coin": e["coin"], **e["outcome"]}) + "\n")
    L = [len(render(e, "N2")) for e in ev]
    print(f"events {len(ev)}  skipped {sk}  N2 chars median {statistics.median(L):.0f} max {max(L)}")
    from collections import Counter
    print(Counter(e["coin"] for e in ev).most_common(12))

if __name__ == "__main__":
    main()
