#!/usr/bin/env python3
"""News layer: headlines of the 7 days before asof, first seen before asof.

  python3 news.py fetch [--min-asof 2025-03-01] [--max-asof ...]   # network, cached
  python3 news.py build                                             # offline
"""
import argparse, json, os, re, sys, time, datetime as dt
import urllib.parse, urllib.request, urllib.error

BENCH = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
SETTLE = os.path.join(BENCH, "data/weekly-v1/settlements.jsonl")
OUT_DIR = os.path.join(BENCH, "data/weekly-v2/layers")
CACHE = os.path.join(BENCH, "data/weekly-v2/cache/gdelt")
LOCAL = "/Users/suenot/arena-run/news-crypto/headlines.jsonl"
API = "https://api.gdeltproject.org/api/v2/doc/doc"
MAX_ITEMS, MAX_TITLE, MAX_CHARS = 8, 140, 1200

QUERY = {
    "BTC": "(bitcoin OR BTC)", "ETH": "(ethereum OR ether)", "SOL": "solana",
    "BNB": '("binance coin" OR BNB)', "LINK": "chainlink", "DOT": "polkadot",
    "TRX": "tron", "BCH": '("bitcoin cash")', "UNI": "uniswap",
}
KEYWORDS = {
    "BTC": ["bitcoin", "btc"], "ETH": ["ethereum", "ether"], "SOL": ["solana"],
    "BNB": ["binance coin", "bnb"], "LINK": ["chainlink"], "DOT": ["polkadot"],
    "TRX": ["tron"], "BCH": ["bitcoin cash"], "UNI": ["uniswap"],
}


def coin_of(pair):
    return pair[:-4] if pair.endswith("USDT") else pair


def parse_ts(s):
    s = s.replace("-", "").replace(":", "")
    s = s.rstrip("Z")
    return dt.datetime.strptime(s, "%Y%m%dT%H%M%S").replace(tzinfo=dt.timezone.utc)


def asof_dt(s):
    return dt.datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)


def clean_title(t):
    t = re.sub(r"\s+", " ", t or "").strip()
    if len(t) > MAX_TITLE:
        t = t[: MAX_TITLE - 1].rsplit(" ", 1)[0].rstrip(",;:- ") + "\u2026"
    return t


def norm(t):
    return re.sub(r"[^a-z0-9]+", " ", t.lower()).strip()


def age_label(asof, seen):
    h = (asof - seen).total_seconds() / 3600.0
    if h < 48:
        return "%dh ago" % max(1, int(h))
    return "%dd ago" % int(h // 24)


def build_text(coin, asof, items):
    """items: list of (title, first_seen datetime, rank). Ordered by relevance already.
    Only items with first_seen < asof and >= asof-7d are used."""
    kws = KEYWORDS.get(coin, [])
    lo = asof - dt.timedelta(days=7)
    seen_n, good = set(), []
    for idx, (title, fs, _r) in enumerate(items):
        if not (lo <= fs < asof):
            continue
        t = clean_title(title)
        n = norm(t)
        if len(n) < 12 or n in seen_n:
            continue
        seen_n.add(n)
        hit = any(k in t.lower() for k in kws)
        good.append((0 if hit else 1, idx, t, fs))
    good.sort(key=lambda x: (x[0], x[1]))
    lines = []
    for _h, _i, t, fs in good[:MAX_ITEMS]:
        lines.append("[%s] %s" % (age_label(asof, fs), t))
    text = "\n".join(lines)
    while len(text) > MAX_CHARS and lines:
        lines.pop()
        text = "\n".join(lines)
    return text, len(lines)


def load_settle():
    return [json.loads(l) for l in open(SETTLE)]


def cache_path(coin, asof_s):
    return os.path.join(CACHE, "%s_%s.json" % (coin, asof_s[:10]))


def load_cache(coin, asof_s):
    p = cache_path(coin, asof_s)
    if os.path.exists(p):
        d = json.load(open(p))
        return [(a[0], parse_ts(a[1]), i) for i, a in enumerate(d["items"])]
    return None


def load_local():
    out = {}
    if not os.path.exists(LOCAL):
        return out
    for l in open(LOCAL):
        try:
            r = json.loads(l)
        except Exception:
            continue
        ts = dt.datetime.fromtimestamp(r["ts"], dt.timezone.utc)
        for c in r.get("coins", []):
            out.setdefault(c, []).append((r["text"], ts, 0))
    return out


def fetch_one(coin, asof_s, log):
    a = asof_dt(asof_s)
    q = QUERY[coin] + " sourcelang:english"
    params = {"query": q, "mode": "artlist", "format": "json", "maxrecords": "75",
              "sort": "hybridrel",
              "startdatetime": (a - dt.timedelta(days=7)).strftime("%Y%m%d%H%M%S"),
              "enddatetime": a.strftime("%Y%m%d%H%M%S")}
    url = API + "?" + urllib.parse.urlencode(params)
    delay = 10
    for attempt in range(8):
        time.sleep(5.5)
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 bench-news"})
            body = urllib.request.urlopen(req, timeout=60).read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            log("HTTP %s %s %s" % (e.code, coin, asof_s))
            time.sleep(delay); delay = min(delay * 2, 300); continue
        except Exception as e:
            log("ERR %r %s %s" % (e, coin, asof_s))
            time.sleep(delay); delay = min(delay * 2, 300); continue
        if body.lstrip().startswith("Please limit") or "limit requests" in body[:200]:
            log("throttle %s %s" % (coin, asof_s)); time.sleep(delay); delay = min(delay * 2, 300); continue
        try:
            d = json.loads(body) if body.strip() else {}
        except Exception:
            log("badjson %s %s %r" % (coin, asof_s, body[:80])); time.sleep(delay); delay = min(delay * 2, 300); continue
        items = []
        for ar in d.get("articles", []):
            if ar.get("language", "English") != "English":
                continue
            items.append([ar.get("title", ""), ar.get("seendate", "")])
        os.makedirs(CACHE, exist_ok=True)
        json.dump({"coin": coin, "asof": asof_s, "items": items}, open(cache_path(coin, asof_s), "w"),
                  separators=(",", ":"))
        return len(items)
    return None


def cmd_fetch(args):
    rows = load_settle()
    need = sorted({(r["asof"], coin_of(r["pair"])) for r in rows
                   if args.min_asof <= r["asof"][:10] <= args.max_asof}, reverse=True)
    # demo window newest first? demo first, then older newest-to-oldest
    demo = [x for x in need if x[0][:10] >= "2025-03-01"]
    old = [x for x in need if x[0][:10] < "2025-03-01"]
    todo = demo + old
    lg = lambda m: print(time.strftime("%H:%M:%S"), m, flush=True)
    n = 0
    for asof_s, coin in todo:
        if os.path.exists(cache_path(coin, asof_s)):
            continue
        k = fetch_one(coin, asof_s, lg)
        n += 1
        lg("%d/%d %s %s -> %s" % (n, len(todo), coin, asof_s[:10], k))


def cmd_build(args):
    rows = load_settle()
    local = load_local()
    os.makedirs(OUT_DIR, exist_ok=True)
    out, cov_month, ids_month = [], {}, {}
    for r in rows:
        coin, a = coin_of(r["pair"]), asof_dt(r["asof"])
        m = r["asof"][:7]
        ids_month[m] = ids_month.get(m, 0) + 1
        items = load_cache(coin, r["asof"]) or []
        n_g = len(items)
        items = items + local.get(coin, [])
        text, n = build_text(coin, a, items)
        if n == 0:
            continue
        out.append({"id": r["id"], "text": text,
                    "meta": {"n": n, "gdelt_candidates": n_g, "source": "gdelt" + ("+local" if coin in local and any(a - dt.timedelta(days=7) <= x[1] < a for x in local[coin]) else "")}})
        cov_month[m] = cov_month.get(m, 0) + 1
    with open(os.path.join(OUT_DIR, "news.jsonl"), "w") as f:
        for o in out:
            f.write(json.dumps(o, ensure_ascii=False) + "\n")
    have = {o["id"] for o in out}
    miss = [r["id"] for r in rows if r["id"] not in have]
    demo_ids = [r["id"] for r in rows if r["asof"][:10] >= "2025-03-01"]
    cov = {"rows": len(out), "ids_total": len(rows), "missing_ids_sample": miss[:20],
           "demo_window": {"ids": len(demo_ids), "rows": sum(1 for i in demo_ids if i in have)},
           "by_month": {m: {"ids": ids_month[m], "rows": cov_month.get(m, 0)} for m in sorted(ids_month)},
           "notes": "GDELT DOC 2.0 titles (English, seendate<asof) plus local Feb-2026 headlines; ids without headlines have no row."}
    json.dump(cov, open(os.path.join(OUT_DIR, "news.coverage.json"), "w"), indent=1)
    print(json.dumps({k: cov[k] for k in ("rows", "ids_total", "demo_window")}))


def main():
    ap = argparse.ArgumentParser()
    sp = ap.add_subparsers(dest="cmd", required=True)
    f = sp.add_parser("fetch"); f.add_argument("--min-asof", default="0000-00-00"); f.add_argument("--max-asof", default="9999-99-99")
    sp.add_parser("build")
    a = ap.parse_args()
    {"fetch": cmd_fetch, "build": cmd_build}[a.cmd](a)


if __name__ == "__main__":
    main()
