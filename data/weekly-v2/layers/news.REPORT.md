# news layer report

Built: benchmark/layers/news.py (fetch = GDELT DOC with cache, build = offline), test_news.py. Output data/weekly-v2/layers/news.jsonl, news.coverage.json.

Rows: 18 of 1381 ids (demo window: 18 of 455). 17 come from the local Feb-2026 headlines file, 1 from GDELT cache. 4 GDELT (coin, week) responses cached in data/weekly-v2/cache/gdelt/.

Gaps: GDELT answers HTTP 429 almost always (about 4 responses in 25 min with 5.5 s spacing and backoff up to 300 s), so coverage is essentially empty outside Feb 2026. Telegram archive route was blocked: the news API helper returns {"detail":"Invalid auth-service token"} (token expired; helper not read). No Telegram probe of the time range was possible.

Tests: python3 -m unittest test_news: 4 run, OK, 1 skipped (random-20 causality needs >=20 cached ids; the fixture causality tests pass: headlines with seen >= asof never appear).

Caveats: the GDELT fetcher may still be running in the background (python3 news.py fetch, log data/weekly-v2/cache/fetch.log); rerun "news.py build" later to pick up new cache files. Needs a fresh token for the Telegram source.
