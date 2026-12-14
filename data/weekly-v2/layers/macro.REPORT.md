# macro layer report

Built: benchmark/layers/macro.py (builder + CLI), test_macro.py, data/weekly-v2/layers/macro.jsonl and macro.coverage.json.

- Rows: 1381 of 1381 ids (demo window asof >= 2025-03-01: 455 of 455). No gaps. Max text length 772 chars.
- Text: SPX 1d/5d/20d returns, distance from 50d/200d average, 20d realized vol vs 1y median, VIX bucket, 1d/5d change, VIX and VVIX 252-session percentile ranks, VIX minus realized vol, 10Y change in bp (5, 20 sessions), CP-09 state, trend side and sessions in state, plus a second "Regime:" line (risk-on/off/mixed; rules in the module docstring).
- Availability: Cboe sessions < asof date (Monday uses Friday); FRED values < previous weekday of asof (Monday uses Thursday).
- Test: python3 -m unittest test_macro in benchmark/layers: 8 tests OK (25 random asofs: +30 days of future gives identical text; poisoned future values give identical text; blind/length checks).
- Caveats: FRED US-holiday lag not modelled (weekday only). Cboe VIX has bars on some SPX holidays (e.g. Jul 4); handled. CP-09 count capped at 40 sessions ("at least 40"). CP-09 uses the engine from control-panel-engine via sys.path. Settlement "up" never read.
