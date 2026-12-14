# Changelog

All notable changes to this project are documented here.

## [Unreleased]

### Added

- News-event benchmark (v3), the task the Jev models and Kairos are built for: one headline, one coin, answer Buy, Sell or Skip. Same protocol as the public arena of a competing lab: entry on the first 1-minute bar 60 s after the headline reached the database, fixed hold, 13 bp round trip. `benchmark/news_v3.py` builds the inputs (headline, this coin's 1h, 4h and 1d candles, macro from US index, credit, gold, dollar and VIX ETFs plus Cboe VIX), every candle is a complete bar closed before the headline (asserted, with tests); `benchmark/news_v3_eval.py` scores decisions with one position per coin and hour-block bootstrap intervals.
- First week built: 2026-02-09..16, 1,718 headline-coin events from the katelabs point-in-time archive. Inputs are not published (licence is non-commercial); only results will be.

## [0.15.3] - 2026-12-14

### Added

- "Data layers" is back with Jev models only. First panel: Laya, Open-Jev and GLiNER2.5-Decide on the v1 text over all three years (1,381 decisions, 155 weeks), with 95% intervals from a bootstrap over whole weeks and the four baselines. None beats "always cash" or "always long" by a margin outside the interval; Open-Jev answers "up" every week, so it equals "always long" exactly; GLiNER answers up or down only, so it has no Brier score.
- `scripts/`-free server queue: the layered inputs (V1 candles, V2 candles and macro) for the last 51 weeks run on the Jev models on server1 one model at a time (Laya, then Open-Jev, then GLiNER), results will be added to the same section when they finish.

### Changed

- `v2.py eval` accepts answers without probabilities (prediction only) and then reports no Brier score or log loss.

## [0.15.2] - 2026-12-14

### Removed

- The "Data layers" results are withdrawn from the site (the section hides until there are results). The 0.15.1 table compared Haiku 5.5, Sonnet 5.5 and GPT-OSS 20B, which are not Jev Bench participants. The responses stay in `data/weekly-v2/runs/` as reference only. The layers and `v2.py eval` stay; the next results must come from the Jev models.

## [0.15.1] - 2026-12-14

### Added

- First measured results of the layered benchmark (site section "Data layers", `results/v2/`): Haiku 5.5 on all 1,381 decisions of three years and on the last 51 weeks with each layer switched on, Sonnet 5.5 (first 100 decisions only: the OpenRouter balance allowed no more) and GPT-OSS 20B against Haiku on the same decisions. Over three years neither the candles nor the macro layer gives a measurable edge (accuracy 49.0% to 49.4%, intervals contain 50%). In the last 51 weeks, which fell, candles raise Haiku from 51.4% to 54.5% and the strategy cards to 54.9%, which equals the "always cash" baseline (54.9%) and earns less.
- Model responses of every run in `data/weekly-v2/runs/`.

### Changed

- Variant V3 is now "V2 plus the Control Panel strategy cards"; the news layer has no historical coverage (GDELT answers 429, the Telegram archive token has expired) and is left out of the variants. `layers/news.py` stays for live weeks.
- The model request asks for JSON with `response_format` and allows reasoning tokens (4,000 max), because some models returned empty text at 60 tokens.

## [0.15.0] - 2026-12-14

### Added

- Layered benchmark v2 (`benchmark/v2.py`, spec in `benchmark/V2-SPEC.md`): the same 1,382 weekly decisions and the same frozen outcomes as v1, but the model can also see multi-timeframe candles (1h, 4h, 1d, 1w), macro context (SPX, VIX, VVIX, US 10Y, CP-09 state) and, when built, news headlines and Control Panel strategy cards. Variants V0 to V4 switch layers on one at a time, so each layer's contribution is measured.
- Layer builders `benchmark/layers/candles.py` (from the one-minute archive, server1) and `macro.py` (Cboe, FRED, the CP-09 engine), each with a point-in-time test (the text must not change when future data is appended) and a blindness check (no pair, dates or price levels).
- `v2.py eval`: accuracy, Brier score, log loss and long/cash return per contender, 95% intervals from a bootstrap that resamples whole weeks, paired difference against the "always long" baseline, and four baselines (always long, always cash, 7-day momentum, 7-day reversal).
- Site section "Data layers" with the results (`data/v2.json`).

### Changed

- Tie rule for probabilities: p_up of exactly 0.5 counts as "down" and the prompt forbids it; models must take a side.

## [0.14.0] - 2026-12-14

### Added

- Variant N (news) on 2026-W07 and W08 with real headlines from the new news-warehouse-crypto service (GDELT history, about 2,800 distinct headlines with a coin tag, up to three per coin from the last 6 hours, 50% of events have at least one) for Kairos, GPT-6 Luna Decisions and Microsoft Decision 1.1. `load_headlines` reads an export of that service (`news/headlines.jsonl`, first-seen seconds and coin tags) before the Telegram archive.
- Result: news does not change the picture. Kairos, the model built around news, goes from -13.82% to -11.19% (W07) and -13.36% to -13.02% (W08), hourly accuracy 49.8% to 51.3% and 51.3% to 52.1%; the two others move by up to 1.5 points in either direction. All stay below flat. Kairos is trained for a news item and a seven-day horizon, so an hourly decision on a headline digest is outside what it was made for.

### Added

- `arena/strategy_pack.py` and `arena/strategy_agent.py`: a general LLM (tested with Claude Sonnet 5.5 through OpenRouter) trades the arena with the Control Panel strategy cards in a cached prompt (82 cards, 67 thousand characters, page references and source names removed; the pack hash is printed) and the FULL state of nine anonymous instruments per request, one request per decision hour. Answers become the usual response rows, so `arena settle` treats it like any other model. First run on 2026-W07 and W08 FULL cost about 5 USD: with "flat unless a card applies" in the prompt it answered flat in 1511 of 1512 and 1512 of 1512 decisions (-0.08% and 0.00%), so it is a flat clone, not a result; not published.

## [0.13.1] - 2026-12-13

### Added

- JevK5 (4B, Q4_K_M, llama.cpp Vulkan on the RX 580 of server1) in both replay rounds, 2026-W07 and 2026-W08: -8.67% and -9.46%, below flat in both; the rounds are settled again with seven models.

## [0.13.0] - 2026-12-13

### Added

- Track B on 2026-W07, replay: six model inputs (D derivatives, S1 rule panel, S2 intraday structure, S3 swing structure, SALL all three strategy sources, FULL everything with news) settled for GPT-6 Luna Decisions and Microsoft Decision 1.1, 12 runs through the OpenRouter Decisions API. They appear in the arena section as the "what the model sees" switch. Result: no variant lifts hourly accuracy above 50% (range 48.2 to 50.7%) and every run stays below flat; the extra data does not help these two models on this week. The news block is empty for most coins, the rule panel is mostly "0 of 0".

### Fixed

- Russian title of the arena section showed raw HTML.

## [0.12.1] - 2026-12-13

### Fixed

- `data/rounds.json` was missing on the live site (404): the Cloudflare asset allowlist `site/.assetsignore` did not list it, so the weekly arena section stayed hidden. Now listed.

## [0.12.0] - 2026-12-13

### Added

- Weekly arena on the site (section 05, `#arena`): week archive (newest first), a replay or live label, a switch for what the model sees (base text and the track B variants), a ranking table with return, drawdown, accuracy, share of flat answers, trades and latency p50, and the account curves of all models and baselines. It reads `data/rounds.json`, built by `scripts/build_site.py` from `results/rounds`; track B inputs are never published, only their hash. English and Russian.
- Test for the public rounds view (no event text, 169 curve points, hashes present).

### Added

- `arena/state_b.py`: model-facing text blocks of track B (derivatives, intraday and swing structure of the Control Panel smart-money sources, rule panel of the daily source, news) and the variants A, D, S1, S2, S3, SALL, N, FULL. Variants are built from a prepared track A round by the new command `python3 -m arena prepare-b --src <round dir> --extras <dir> --variant D --out <dir>`: same events and plan, longer text, round id with the variant (2026-W07-D). 6 tests.

## [0.11.0] - 2026-12-13

### Added

- `adapters/openrouter_decide.py`: one adapter for any decision model on the OpenRouter Decisions API (`POST /api/alpha/decisions`, slug from `OPENROUTER_DECISIONS_MODEL`). Arena entries `gpt_6_luna_decisions` (openai/gpt-6-luna-decisions) and `microsoft_decision_1_1` (microsoft/microsoft-decision-1.1), pinned in `arena/extra-pins.json`.
- Both models ran on the replay rounds 2026-W07 and 2026-W08 (1512 decisions each, 0 errors, about 4 minutes a round, about 0.17 USD in total). JevK5 W07 is included too. Neither beats flat: W07 microsoft_decision_1_1 -6.38%, gpt_6_luna_decisions -10.24%; W08 -9.44% and -10.29%.

### Changed

- The catalog cards of the two models now point to OpenRouter (no OpenAI or Azure key needed).

## [0.10.0] - 2026-12-13

### Added

- Two hosted decision APIs added to the catalog at the owner request, both pending (not run): OpenAI GPT-6 Luna Decisions (Decisions API, `POST /v1/decisions`, about $0.10 per million input tokens, so both replay rounds cost about 0.12 USD) and Microsoft Decision 1.1 (Microsoft Foundry, about $0.04 per million input tokens). Each card says why it has not run: OpenAI needs an API key and Foundry needs an Azure endpoint and key, neither is on file. The catalog on the site now lists 36 models.

## [0.9.0] - 2026-12-13

### Added

- 17 catalog entries from the awesome-jev lists, all pending (not run), each pinned by source commit and Hugging Face revision: Mica v0.5 4B, Decider 4B, Jev-Style 0.8B Decision v3, OpenJev 4B, SelfJev 4B, RSI-Jev 0.8B and 2B, Deem 4B, Karar 4B, Decision 1.0 Lux 9B, AutoTrust Decider Mini 9B and Pro 27B, Bonsai-JEV, WaterSheep, Ru-Jev, and the hosted Cloudflare Clef 27B and TypeSafe Jev (OpenRouter). The catalog on the site now lists 34 models; the card of each says why it has not run yet (size for the RX 580, license, text-only input). Domain models (logs, medical, cyber, driving, audio) and keyword-stuffed "JEV-27B-Desktop" repositories were left out. Research note: jev-bots `research/NEW-OPEN-MODELS-2026-12.md`.
- `arena/models.json` entry `jevk5` for the RX 580 (llama.cpp Vulkan server) and `arena/extra-pins.json` for adapters that never ran in the weekly benchmark.

### Changed

- The benchmark test no longer hardcodes the number of catalog entries.

## [0.8.1] - 2026-12-13

### Added

- Kairos (Minara Cloud API, key `MINARA_CLOUD_KEY` from the owner's shell profile, passed to the adapter as `KAIROS_API_KEY`) joins both replay rounds: 1512 decisions each, one answer lost to an adapter exit in 2026-W08 and counted as flat. Result: -13.82% (2026-W07) and -13.36% (2026-W08), hourly accuracy 49.8% and 51.3%, 913 and 1004 trades, median latency 0.85 s. Kairos is below hold and flat like the local models; only random is worse.

## [0.8.0] - 2026-12-13

### Added

- First two arena rounds, replayed on Warehouse history (`results/rounds/2026-W07.json`, `2026-W08.json` with decision journals; mode `replay`, diagnostic only: models may have seen these dates and the daily context uses the latest series revision). 1512 hourly decisions per model per round, no errors. Paper result over the week: flat 0.00%; hold -0.80% and -0.57%; nico_open_jev -5.78% and -7.80%; gliner25 -8.67% and -11.88%; laya -11.50% and -11.17%; 24-hour momentum -7.50% and -0.17%; random -17.29% and -14.00%. Hourly direction accuracy of the models is 47.6 to 50.2%, a coin flip, and the fee and slippage on 600+ trades a round turn that into a loss.
- Replay runs on any host: the models (checked by checkpoint SHA-256) run on Apple silicon with torch 2.8.0 on CPU and a Homebrew node for nico_open_jev; laya and gliner25 answers match server1 exactly, nico_open_jev differs in the third decimal of its probability (node and platform floats), so every round is computed on one host.

- Hourly arena engine (`arena/`, config version 2): Warehouse hourly bars, the model state text, a round planner that gives models only opaque ids and text, the long / short / flat policy with per-model margins, a paper simulator (fee and slippage per side, a long-to-short switch pays two units) with four baselines, hourly variants of the pinned adapters (SHA-256 checked), an invoker that turns a failed event into a flat answer and resumes after a stop, the `prepare`, `invoke` and `settle` commands and 33 offline tests.
- Weekly arena groundwork (`arena/`): frozen config (nine USDT pairs, 100,000 USD start split into equal slots, long / short / flat, fees as in the benchmark), the decision policy that maps an adapter answer to an action, and `calibrate.py`, which freezes a flat margin per model from its published historical answers so models with different confidence scales go flat about equally often. Adapter errors and late answers are flat; latency is in microseconds. No live runs yet.

### Changed

- `taskset` core pinning in the arena runner is used only where it exists (Linux).
- Clarify when checkpoint hash manifests were recorded relative to the initial inference runs.
- Host the static dashboard on Cloudflare Workers with a separate, allowlisted build directory.
- Rebuild the dashboard around one pair-by-model matrix (return, drawdown or accuracy; full period or a single year; difference to hold or 7-day momentum), an accuracy table with Brier score and latency in microseconds or milliseconds, the full model catalog grouped by status, and the method summary. It uses the Marketmaker theme from themes.marketmaker.cc and coin logos from logos.marketmaker.cc, and follows the system light or dark mode.
- Redesign the dashboard as a scroll-driven landing in the manipulators.marketmaker.cc style: a live weekly-decision hero, a pinned animation of one benchmark week, the pair-by-model matrix, an accuracy race against the always-down answer, an accuracy-versus-return rank chart, catalog cards and the method notes. English by default with a Russian version (toggle or ?lang=ru), light and dark theme, reduced motion respected; every number still comes from data/summary.json.

## [0.7.0] - 2026-11-22

### Added

- Run hosted DMind Kairos through the Minara Cloud System One API on all 1,382 weekly benchmark inputs.
- Publish the complete Kairos response stream and its reproducibility records alongside the existing measured engines.

### Changed

- Include Kairos in the dashboard and distinguish hosted model provenance from pinned local source and weights.
- Validate the dashboard catalog against the benchmark inventory.

## [0.6.0] - 2026-09-26

### Added

- Publish complete GLiNER2.5-Decide and nico-martin/open-jev response streams and their environment and artifact provenance.
- Compare three measured engines with hold and seven-day momentum across the same nine pairs and partial or full calendar periods.
- Publish checkpoint hash manifests and a reproducible one-event Nico option-order diagnostic.

### Changed

- Update the live dashboard from one to three verified model runs while the remaining CPU queues continue.

### Fixed

- Compare independently replayed result rows by model, pair, and period instead of depending on response-file argument order.
- Check all local checkpoint files during measured-model setup and verify Nico's npm lockfile in the publication replay.

## [0.5.0] - 2026-09-26

### Added

- Add pinned CPU adapters and reproduction guides for Kev, NanoJev, minojev, AnyJev, mini-jev, and Zefan-Cai/Open-Jev, with real one-event protocol checks.
- Publish Laya's complete response stream, sealed settlement rows, environment record, and a checksum and replay verifier for measured engines.
- Add a model-by-pair full-period comparison matrix with matching hold and seven-day momentum reference rows.
- Add durable, resumable server queues for the longer CPU runs.

### Changed

- Describe this as an exploratory retrospective comparison, including unknown model-training cutoffs and the order in which adapters were finished.
- Update the 16-engine inventory with pinned weight revisions and observed run status.

### Fixed

- Verify exact event IDs before a completed NanoJev or minojev response file is accepted by its queue.

## [0.4.0] - 2026-09-26

### Added

- Add checksum-verified CPU adapters and reproduction guides for JevK5 GGUF, SemIf, nico-martin/open-jev ONNX, and GLiFormer large-v1.
- Add a deterministic event sharding and response merge helper for long CPU inference runs.

### Changed

- Pin the exact GGUF and ONNX weight revisions used in real one-event protocol smokes, separate from upstream source commits. Mark full runs as pending until their complete responses pass evaluation.

## [0.3.0] - 2026-09-26

### Added

- Publish actual nine-pair, three-year baseline aggregates and precise engine compatibility statuses.
- Add verified CPU adapters and setup paths for GLiNER2.5-Decide, Laya, and Simple Jev; show code and weight revisions separately.
- Resume long model invocations from an exact response prefix.

### Fixed

- Score a week when its scheduled entry and exit minute opens exist, without selecting on the completeness of intervening future days. Supersede the original settlement hash before model evaluation.
- Enforce a one-hour model deadline across potentially simultaneous decisions and make partial adapter output subject to timeout.
- Label drawdown as sampled at weekly marks and leave Brier absent for class-only responses.

### Security

- Exclude local Vercel environment and project-link files from static deployment uploads.

## [0.2.0] - 2026-09-26

### Added

- Commit 1,382 causal model-facing weekly requests, pair coverage, and SHA-256 commitments for the sealed settlement file before model inference.

## [0.1.0] - 2026-09-26

### Added

- Public source inventory for 16 Jev-style decision engines and their pinned revisions.
- Causal warehouse replay, fixed long/cash policy, comparison baselines, and prefix audit.
- CPU adapters for GLiNER2.5-Decide, Laya, and GLiFormer.
- Static dashboard with model coverage and per-pair results loaded from the public summary.
