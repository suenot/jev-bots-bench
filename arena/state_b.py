"""Model-facing state text of the arena, track B: the track A text plus extra context blocks.

Blocks (each is short, plain English, and uses only data that is closed at the decision time; the coin is never named):
- derivatives: funding, mark-index basis, open interest change, liquidations (CryptoHFTData, binance_futures)
- smart money, source 2 (intraday): session, previous-day liquidity sweep, premium or discount, nearest hourly FVG
- smart money, source 3 (swing): 4-hour FVG, daily structure, range break and return
- rule panel, source 1: states of the daily rule ports of the Control Panel on US market series
- news: headlines of announcement channels that mention the coin (Telegram archive of News Warehouse)
Variants combine the blocks; "A" is the plain track A text.
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path

HOUR = 3600
VARIANTS = {
    "A": [],
    "D": ["derivatives"],
    "S1": ["panel"],
    "S2": ["sm2"],
    "S3": ["sm3"],
    "SALL": ["panel", "sm2", "sm3"],
    "N": ["news"],
    "FULL": ["derivatives", "panel", "sm2", "sm3", "news"],
}


def _pct(x: float, digits: int = 2) -> str:
    return f"{x * 100:+.{digits}f} percent"


def derivatives_text(features: dict, decision_ts: int) -> str:
    """features: {hour_start_ms: {...}} of one coin. The last closed hour starts at decision_ts - 1h."""
    def at(hours_back: int):
        return features.get(str((decision_ts - hours_back * HOUR) * 1000)) or {}
    now, prev1, prev24 = at(1), at(2), at(25)
    parts = []
    if "funding_rate" in now:
        parts.append(f"funding {_pct(now['funding_rate'], 4)} per 8 hours")
    if "basis" in now:
        parts.append(f"mark-index basis {_pct(now['basis'], 3)}")
    if "oi_value" in now and prev1.get("oi_value"):
        parts.append(f"open interest 1-hour {_pct(now['oi_value'] / prev1['oi_value'] - 1)}")
    if "oi_value" in now and prev24.get("oi_value"):
        parts.append(f"24-hour {_pct(now['oi_value'] / prev24['oi_value'] - 1)}")
    if "funding_rate" in now:  # no liquidation file for an hour means no liquidations
        parts.append(f"liquidated in the last hour: longs {now.get('liq_long_usd', 0) / 1000:.0f} thousand USD, "
                     f"shorts {now.get('liq_short_usd', 0) / 1000:.0f} thousand USD")
    if not parts:
        return ""
    return " Derivatives: " + "; ".join(parts) + "."


def _session(hour: int) -> str:
    if hour < 8:
        return "Asia"
    if hour < 13:
        return "London"
    if hour < 21:
        return "New York"
    return "late"


def _fvg(bars: list[dict]) -> str:
    """Nearest unfilled three-candle gap in the list (oldest first), as 'bullish gap X percent below' or ''."""
    last = bars[-1]["close"]
    for i in range(len(bars) - 1, 1, -1):
        a, c = bars[i - 2], bars[i]
        if c["low"] > a["high"]:  # bullish gap between a.high and c.low
            lo, hi = a["high"], c["low"]
            if all(b["low"] > lo for b in bars[i + 1:]):
                return f"nearest open bullish gap {(last / hi - 1) * 100:+.2f} percent from price"
        if c["high"] < a["low"]:
            lo, hi = c["high"], a["low"]
            if all(b["high"] < hi for b in bars[i + 1:]):
                return f"nearest open bearish gap {(last / lo - 1) * 100:+.2f} percent from price"
    return "no open gap"


def smart_money_2_text(bars: dict, decision_ts: int) -> str:
    """Intraday: session of the next hour, previous-day liquidity sweep, premium or discount of the last 24 hours, hourly gap."""
    hist = [bars[decision_ts - i * HOUR] for i in range(24, 0, -1)]
    last = hist[-1]["close"]
    when = datetime.fromtimestamp(decision_ts, timezone.utc)
    day_start = decision_ts - (decision_ts % 86400)
    prev = [bars[h] for h in range(day_start - 86400, day_start, HOUR) if h in bars]
    parts = [f"session {_session(when.hour)}" + (", weekend" if when.weekday() >= 5 else "")]
    if len(prev) == 24:
        pdh, pdl = max(b["high"] for b in prev), min(b["low"] for b in prev)
        recent = hist[-6:]
        swept_high = any(b["high"] > pdh for b in recent) and last < pdh
        swept_low = any(b["low"] < pdl for b in recent) and last > pdl
        parts.append("previous-day high swept and rejected" if swept_high else
                     "previous-day low swept and rejected" if swept_low else
                     f"price vs previous-day low {(last / pdl - 1) * 100:+.2f} percent, vs high {(last / pdh - 1) * 100:+.2f} percent")
    hi, lo = max(b["high"] for b in hist), min(b["low"] for b in hist)
    pos = (last - lo) / (hi - lo) if hi > lo else 0.5
    zone = "premium" if pos > 0.5 else "discount"
    ote = " (optimal entry band)" if 0.62 <= (pos if pos > 0.5 else 1 - pos) <= 0.79 else ""
    parts.append(f"24-hour range position {pos:.2f}, {zone}{ote}")
    parts.append(_fvg(hist))
    return " Intraday structure: " + "; ".join(parts) + "."


def _agg(bars: list[dict], n: int) -> list[dict]:
    out = []
    for i in range(0, len(bars) - n + 1, n):
        chunk = bars[i:i + n]
        out.append({"open": chunk[0]["open"], "high": max(b["high"] for b in chunk), "low": min(b["low"] for b in chunk), "close": chunk[-1]["close"]})
    return out


def smart_money_3_text(bars: dict, decision_ts: int) -> str:
    """Swing: 4-hour gap, daily structure of the last 3 days, range break and return over 5 days."""
    hist = [bars[decision_ts - i * HOUR] for i in range(120, 0, -1)]
    last = hist[-1]["close"]
    h4 = _agg(hist[-48:], 4)
    days = _agg(hist[-72:], 24)
    parts = [_fvg(h4).replace("gap", "4-hour gap", 1)]
    hh = days[-1]["high"] > days[-2]["high"] > days[-3]["high"]
    ll = days[-1]["low"] < days[-2]["low"] < days[-3]["low"]
    hl = days[-1]["low"] > days[-2]["low"] > days[-3]["low"]
    lh = days[-1]["high"] < days[-2]["high"] < days[-3]["high"]
    parts.append("daily structure up" if hh and hl else "daily structure down" if ll and lh else "daily structure mixed")
    rng = hist[:-24]
    rh, rl = max(b["high"] for b in rng), min(b["low"] for b in rng)
    recent = hist[-24:]
    if any(b["high"] > rh for b in recent) and last < rh:
        parts.append("broke above the previous 4-day range and returned inside")
    elif any(b["low"] < rl for b in recent) and last > rl:
        parts.append("broke below the previous 4-day range and returned inside")
    else:
        parts.append("no range break and return")
    return " Swing structure: " + "; ".join(parts) + "."


def panel_text(detections: list[dict]) -> str:
    """Daily rule ports of the Control Panel on US market series (source 1). Uses details only, no strategy names or codes."""
    ok = [d for d in detections if d.get("status") == "ok"]
    live = [d for d in ok if d.get("state") in ("at_level", "confirmed")]
    items = []
    for d in live[:5]:
        detail = (d.get("detail") or "").split("\n")[0].split(" | ")[0].strip()
        items.append(f"{d['state'].replace('_', ' ')}" + (f" ({detail[:50]})" if detail else ""))
    text = f" Rule panel on daily US market data: {len(live)} of {len(ok)} rules active"
    return text + ("; " + "; ".join(items) if items else "") + "."


def news_text(headlines: list[str]) -> str:
    if not headlines:
        return " News in the last 6 hours: none."
    return " News in the last 6 hours: " + " | ".join(h[:110] for h in headlines[:3]) + "."


def build_variant(variant: str, base: str, *, features=None, bars=None, decision_ts=None, detections=None, headlines=None) -> str:
    text = base
    for block in VARIANTS[variant]:
        if block == "derivatives":
            text += derivatives_text(features or {}, decision_ts)
        elif block == "sm2":
            text += smart_money_2_text(bars, decision_ts)
        elif block == "sm3":
            text += smart_money_3_text(bars, decision_ts)
        elif block == "panel":
            text += panel_text(detections or [])
        elif block == "news":
            text += news_text(headlines or [])
    return text


COIN_PATTERNS = {"BTCUSDT": r"\b(btc|bitcoin)\b", "ETHUSDT": r"\b(eth|ethereum)\b", "SOLUSDT": r"\b(sol|solana)\b",
                 "BNBUSDT": r"\b(bnb)\b", "LINKUSDT": r"\b(link|chainlink)\b", "DOTUSDT": r"\b(dot|polkadot)\b",
                 "TRXUSDT": r"\b(trx|tron)\b", "BCHUSDT": r"\b(bch|bitcoin cash)\b", "UNIUSDT": r"\b(uni|uniswap)\b"}


def load_headlines(news_dir: Path) -> list[dict]:
    """Messages of the Telegram archive of News Warehouse: channels only (groups are chat noise), sorted by time."""
    news_dir = Path(news_dir)
    exported = news_dir / "headlines.jsonl"
    if exported.exists():  # export of news-warehouse-crypto: {"ts": first_seen seconds, "text", "coins"}
        rows = [json.loads(line) for line in exported.read_text().splitlines() if line.strip()]
        return sorted(rows, key=lambda r: r["ts"])
    chats = {str(c["id"]): c for c in json.loads((news_dir / "chats.json").read_text())}
    rows = []
    for path in sorted(news_dir.glob("2026-*.jsonl")):
        for line in path.read_text().splitlines():
            m = json.loads(line)
            if chats.get(m["chat"], {}).get("chat_kind") != "channel" or not (m.get("text") or "").strip():
                continue
            rows.append({"ts": int(datetime.fromisoformat(m["ts"]).timestamp()), "text": " ".join(m["text"].split())})
    return sorted(rows, key=lambda r: r["ts"])


def headlines_for(rows: list[dict], pair: str, decision_ts: int, hours: int = 6) -> list[str]:
    rx = re.compile(COIN_PATTERNS[pair], re.I)
    ticker = pair[:-4]
    picked = [r["text"] for r in rows if decision_ts - hours * HOUR < r["ts"] <= decision_ts
              and (ticker in r["coins"] if "coins" in r else rx.search(r["text"]))]
    return picked[-3:]
