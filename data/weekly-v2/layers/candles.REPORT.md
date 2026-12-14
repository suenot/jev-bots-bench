# candles layer report

Built benchmark/layers/candles.py (prepare: 1m parquet to complete hourly bars on server1; build: text from hourly bars, stdlib only). 1m minutes were aggregated on server1 (read-only, nice/ionice, one process); only hourly CSVs and results live in /tmp/candles-v2 there. No minute data copied off.

Rows: 1380 of 1381 ids; demo window (asof >= 2025-03-01) 454 of 455. Max text 817 chars. All rows have every line (0 rows with missing lines).

Gap: e001315 (asof 2025-12-29,) has a missing hour near asof, so core returns were not computable; no row written.

Minute archive: no duplicate or unaligned minutes, 0 incomplete hours in all 9 pairs. LINKUSDT has 36 files (starts a month later); first rows still covered.

Test: python3 -m unittest benchmark.layers.test_candles: 13 tests OK (20 random Mondays, truncated vs +30 days future identical; poisoned future, gap, scale invariance, blindness, format).

Caveats: early rows (first ~5 weeks) show 3 weekly returns, not 4 (data starts 2023-02). 1d RSI14 uses fixed 30-bar lookback, 4h uses 90 bars. Vol ratio windows: 1h last 24h, 4h and 1d last 7d, vs 28d. 7d return matches v1 momentum_7d (checked e000001: -9.02%).
