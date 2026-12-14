# Weekly benchmark v2: layered inputs (spec for layer builders)

Goal: same 1,382 weekly decisions and the same frozen outcomes as v1 (data/weekly-v1/settlements.jsonl: id, pair, asof, up), but the model sees richer inputs, added as separate layers so every layer can be switched on and off (ablation). Decision time = asof (Monday 00:00 UTC). Fill at asof+1h. Predict: will the next 7 days return be up (1) or down (0).

## Output contract (every layer)
- File: data/weekly-v2/layers/<layer>.jsonl, one JSON object per line: {"id": "e000001", "text": "<plain English, <= 1200 chars>", "meta": {...}}.
- One row per id in settlements.jsonl where data exists. Missing rows are allowed; write data/weekly-v2/layers/<layer>.coverage.json with {rows, ids_total, missing_ids_sample, notes}.
- Blind rule (as in v1): the text has NO pair name, NO ticker of the target coin (except news layer, see there), NO calendar dates or years, NO absolute price levels. Relative returns, ratios, z-scores, percentiles, counts only.
- Point-in-time rule: only data available strictly before asof. A daily bar of session D counts as available after that session closes (US sessions: through the previous Friday for a Monday asof). Never use a bar that closes at or after asof.
- Causality test (required): for at least 20 random ids, rebuild the text from data truncated at asof and from data with 30 extra days of future appended; the text must be identical. Put the test in benchmark/layers/test_<layer>.py (stdlib unittest, runnable with python3 -m unittest).
- Numbers: 3 significant digits, signed percent for returns.
- Code goes to benchmark/layers/<layer>.py (builder, argparse CLI, deterministic output, no network at test time).
- Do NOT git commit or push. Do NOT read, print or copy secrets (.env, ~/.zshrc values, tokens). Do not touch files outside the paths named in your brief.

## Layers
- candles: from 1-minute candles of the pair, aggregated to 1h, 4h, 1d, 1w.
- macro: daily market context from SPX, VIX, VVIX, US 10Y yield, plus the CP-09 rule state.
- news: headlines of the prior 7 days that mention the coin, first seen before asof.
- cards: Control Panel strategy cards (built by the lead, not by you).
