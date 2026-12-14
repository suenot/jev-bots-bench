#!/usr/bin/env python3
"""Evaluate Buy / Sell / Skip decisions on the news-event week (benchmark/news_v3.py outputs).

Rule (same as the public arena we compare with): a model trades the side of its probability; Skip when it is not
confident enough. One open position per coin at a time. Fixed hold (default 4h), round trip cost 13 bp.
Intervals: bootstrap over whole clock hours of the week (headlines of one hour share the same market move).

  python3 benchmark/news_v3_eval.py --dir data/news-v3/week-2026-02-09 --hold 4h laya-N0=...responses.jsonl ...
"""
from __future__ import annotations
import argparse, json, random, statistics as st

COST = 13.0
HOLD_S = {"15m": 900, "1h": 3600, "4h": 14400}

def read(p): return [json.loads(l) for l in open(p) if l.strip()]

def p_up(r):
    if "probabilities" in r: return float(r["probabilities"]["up"])
    if r.get("prob_up") is not None: return float(r["prob_up"])
    return 0.75 if r["prediction"] == "up" else 0.25

def decide(ps, rule, margin):
    """list of 'B' / 'S' / '-' in time order. rule 'abs': |p-0.5| >= margin; 'rel': p versus the median of the previous 200 own answers."""
    out = []
    for i, p in enumerate(ps):
        if rule == "abs":
            base = 0.5
        else:
            hist = ps[max(0, i - 200):i]
            base = st.median(hist) if len(hist) >= 30 else None
        if base is None: out.append("-"); continue
        out.append("B" if p >= base + margin and (rule == "rel" or p > base) else "S" if p <= base - margin else "-")
    return out

def trades(events, sides, hold):
    """apply one-position-per-coin; returns list of (t0, net_bp)."""
    busy = {}; out = []
    for e, s in zip(events, sides):
        if s == "-": continue
        if busy.get(e["coin"], 0) > e["entry_ts"]: continue
        busy[e["coin"]] = e["entry_ts"] + HOLD_S[hold]
        g = e["gross_bp_" + hold]
        out.append((e["t0"], (g if s == "B" else -g) - COST))
    return out

def summary(tr, draws, rng):
    if not tr: return None
    b = [x[1] for x in tr]
    hours = {}
    for t0, v in tr: hours.setdefault(t0 // 3600, []).append(v)
    keys = list(hours)
    means = []
    for _ in range(draws):
        pick = [rng.choice(keys) for _ in keys]
        vals = [v for k in pick for v in hours[k]]
        means.append(sum(vals) / len(vals))
    means.sort()
    return {"n": len(b), "mean_bp": round(st.mean(b), 1), "ci95": [round(means[int(draws * .025)], 1), round(means[int(draws * .975)], 1)],
            "win_pct": round(100 * sum(x > 0 for x in b) / len(b), 1), "total_bp": round(sum(b))}

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default="data/news-v3/week-2026-02-09")
    ap.add_argument("--hold", default="4h"); ap.add_argument("--draws", type=int, default=1000)
    ap.add_argument("--json", default=None)
    ap.add_argument("runs", nargs="*")
    a = ap.parse_args()
    oc = {e["id"]: e for e in read(f"{a.dir}/outcomes.jsonl")}
    rng = random.Random(7)
    results = {}
    def show(name, ev, sides):
        s = summary(trades(ev, sides, a.hold), a.draws, rng)
        results[name] = s
        print(f"{name:34}", "no trades" if not s else f"n={s['n']:5} mean {s['mean_bp']:7.1f} bp  CI [{s['ci95'][0]:7.1f},{s['ci95'][1]:7.1f}]  win {s['win_pct']:5.1f}%  total {s['total_bp']:7} bp")
    all_ids = sorted(oc, key=lambda i: (oc[i]["t0"], i))
    ev_all = [oc[i] for i in all_ids]
    show("baseline: always buy", ev_all, ["B"] * len(ev_all))
    rr = random.Random(3); show("baseline: coin flip", ev_all, [rr.choice("BS") for _ in ev_all])
    for spec in a.runs:
        name, path = spec.split("=", 1)
        rows = {r["id"]: r for r in read(path) if r["id"] in oc}
        ids = sorted(rows, key=lambda i: (oc[i]["t0"], i))
        ev = [oc[i] for i in ids]; ps = [p_up(rows[i]) for i in ids]
        print(f"-- {name}: {len(ids)} of {len(oc)} events answered; p_up median {st.median(ps):.3f}, share above 0.5: {sum(p > .5 for p in ps)/len(ps):.0%}")
        for rule, margin in (("abs", 0.0), ("abs", 0.2), ("abs", 0.35), ("rel", 0.0), ("rel", 0.05)):
            show(f"{name} {rule}{margin:g}", ev, decide(ps, rule, margin))
    if a.json: json.dump({"hold": a.hold, "cost_bp": COST, "results": results}, open(a.json, "w"), indent=1)

if __name__ == "__main__":
    main()
