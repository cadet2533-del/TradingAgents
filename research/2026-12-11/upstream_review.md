# Upstream trading research — 2026-12-11

## Scope and evidence
The companion upstream_candidates.json is a deduplicated discovery inventory of 374 repositories from 14 GitHub searches with star thresholds and up to 50 results per search. It is not a claim that every repository has been audited. Search results omit individual stars, last-push dates and licenses. The figures below are approximate public snapshots from different dates; no profitability is implied by stars. No source was installed or executed, no trading was conducted. Additional cash budget: zero; existing subscription and compute are not unlimited.

## Ranked integration shortlist (priority for this project's paper-trading research, not a global profit ranking)
| Priority | Source | Approx stars (source below) | Extract or evaluate | Action |
|---|---|---|---|---|
| P0 | [microsoft/RD-Agent](https://github.com/microsoft/RD-Agent) | not verified | factor/model joint search, experiment feedback, report-to-factor | inspect quant scenarios and implement thin adapter; avoid paid API by default |
| P0 | [microsoft/qlib](https://github.com/microsoft/qlib) | 49.2k Oct 2026 | factor library, datasets, model selection | independent research baseline, adapt to crypto data explicitly |
| P0 | [freqtrade/freqtrade](https://github.com/freqtrade/freqtrade) | 57.7k Dec 2026 | dry-run, hyperopt, FreqAI, lookahead and recursive analysis | keep execution engine if existing lab uses it |
| P0 | [freqtrade/freqtrade-strategies](https://github.com/freqtrade/freqtrade-strategies) | not verified | reference strategies | inventory and port only after license review |
| P0 | [iterativv/NostalgiaForInfinity](https://github.com/iterativv/NostalgiaForInfinity) | 3.5k Dec 2026 | strategy ensemble, pair selection | challenger, never presume returns |
| P0 | [ccxt/ccxt](https://github.com/ccxt/ccxt) | 45.1k Dec 2026 | normalized exchange interfaces | public read-only data, no credentials |
| P0 | [binance/binance-public-data](https://github.com/binance/binance-public-data) | not verified | historical market data | download permitted public datasets, checksum and timestamp normalization |
| P0 | [bmoscon/cryptofeed](https://github.com/bmoscon/cryptofeed) | not verified | streaming data and receipt timestamps | collect public events if available within limits |
| P0 | [HKUDS/Vibe-Trading](https://github.com/HKUDS/Vibe-Trading) | 39.9k Dec 2026 | agent workflow, research and strategy discovery | compare design and controls with RD-Agent |
| P1 | [polakowo/vectorbt](https://github.com/polakowo/vectorbt) | 9.3k Sep 2026 | vectorized research | verify exact version/license before dependency; use independent NumPy baseline if needed |
| P1 | [QuantConnect/Lean](https://github.com/QuantConnect/Lean) | 23.0k Dec 2026 | fee/slippage/fill models | independent simulator/reference |
| P1 | [nautechsystems/nautilus_trader](https://github.com/nautechsystems/nautilus_trader) | 32.2k Dec 2026 | event driven simulator | independent validation of execution if data available |
| P1 | [hummingbot/hummingbot](https://github.com/hummingbot/hummingbot) | 21.6k Dec 2026 | market-making/arb execution concepts | research only; no live orders |
| P1 | [nkaz001/hftbacktest](https://github.com/nkaz001/hftbacktest) | 5.2k approx | latency, queue positions, tick replay | only if recorded L2/L3 data available |
| P1 | [AI4Finance-Foundation/FinGPT](https://github.com/AI4Finance-Foundation/FinGPT) | 22k Dec 2026 | financial text features | assess time-safe data and model costs |
| P1 | [AI4Finance-Foundation/FinRL](https://github.com/AI4Finance-Foundation/FinRL) | 17.3k Dec 2026 | RL baselines | compare against simple baselines, do not train expensively |
| P1 | [AI4Finance-Foundation/FinRobot](https://github.com/AI4Finance-Foundation/FinRobot) | 8.6k Dec 2026 | financial agent roles | compare research workflow |
| P1 | [jesse-ai/jesse](https://github.com/jesse-ai/jesse) | 8.9k Dec 2026 | strategy research and optimization | reference, commercial extensions excluded |
| P1 | [je-suis-tm/quant-trading](https://github.com/je-suis-tm/quant-trading) | not verified | momentum, reversals, pairs | hypothesis library |
| P1 | [QuantConnect/Research](https://github.com/QuantConnect/Research) | not verified | factor and cointegration examples | reference |
| P2 | [Drakkar-Software/OctoBot](https://github.com/Drakkar-Software/OctoBot) | 6.9k Oct 2026 | grid/DCA | comparator only |
| P2 | [vnpy/vnpy](https://github.com/vnpy/vnpy) | 45.8k Oct 2026 | execution architecture | reference |
| P2 | [mementum/backtrader](https://github.com/mementum/backtrader) | 23.6k Oct 2026 | classic backtests | lower priority due to maintenance |
| P2 | [kernc/backtesting.py](https://github.com/kernc/backtesting.py) | 9.2k Oct 2026 | lightweight simulator | simple cross-check |

Stars snapshots: https://github.com/freqtrade ; https://github.com/HKUDS/Vibe-Trading ; https://github.com/orgs/AI4Finance-Foundation/repositories ; https://github.com/AI4Finance-Foundation/FinRL ; https://tradingagentstack.com/open-source-ai-trading-bots/ (indexed excerpt, direct page inaccessible); https://openbrokerapi.com/github ; https://aiquantnav.com/en/trending ; https://github.com/M0-AR/awesome-ai-trading-mcp ; https://githot.net/projects/iterativv/NostalgiaForInfinity ; https://github.masuit.org/nkaz001/hftbacktest ; https://www.youtube.com/watch?v=y2m1BtEwGus (description only, not video reviewed).

## Broader discovery sources (not counted as individually audited)
- https://github.com/jasmincastilo/best-of-algorithmic-trading — 110 catalog entries reported.
- https://github.com/WallStreetPete/awesome-open-source-trading — 450+ entries and 110+ papers reported by catalog.
- https://quantarenas.com/github/ — >1000 categorized candidates; indexed results only.
- https://github.com/paperswithbacktest/awesome-systematic-trading
- https://github.com/AI4Finance-Foundation/Awesome_AI4Finance
- https://github.com/topics/freqtrade-strategies
- https://github.com/wilsonfreitas/awesome-quant
- https://www.tradingview.com/scripts/ and QuantConnect research/strategy materials: further review required; public visibility is not permission to copy.

## Scientific priority
1. RD-Agent(Q): https://arxiv.org/abs/2505.15155 ; https://proceedings.neurips.cc/paper_files/paper/2025/hash/ac5c2b6e423883cbcacbcccf88491b78-Abstract-Datasets_and_Benchmarks_Track.html — model and factor co-optimization. No independent reproduction here.
2. AlphaAgent https://arxiv.org/abs/2502.16789 — constrained exploration and alpha decay; verify official implementation before import.
3. Liu and Tsyvinski https://www.nber.org/papers/w24877 — momentum and attention as predictive factors in historical data.
4. Makarov and Schoar https://dspace.mit.edu/entities/publication/7f91bfb5-ba77-4d0e-9c79-ec75e104e6cc — market fragmentation and arbitrage; account for transfer, fees, latency and capital constraints.
5. https://www.frontiersin.org/journals/blockchain/articles/10.3389/fbloc.2026.1811716/full — microstructure feature and purged evaluation.
6. https://papers.ssrn.com/sol3/papers.cfm?abstract_id=2460551 and https://escholarship.org/uc/item/4w1110bb — selection bias control and backtest overfitting. Record all trials.
7. News/event data https://gdeltproject.org/data.html — retain observed-at timestamps, not only event dates; verify source coverage. Social signals and macro vintages are additional research, not implemented.

## Integration specification
- Inspect actual lab paths and run existing tests first; current repository root README describes a research CLI, not an execution system. Do not overwrite that upstream architecture blindly.
- Keep one paper execution interface; require dry-run and no trading credentials. Use existing data and free public downloads subject to terms. No auto-install or execution of third-party repo code.
- Build a source registry: pinned commit, license and data terms, stars/forks, latest release/push, test coverage, capabilities, cost, data availability, evidence type, duplicate family. Unknown fields remain unknown. Stars are a discovery signal, not return evidence.
- Build factor/model experiments around RD-Agent/Qlib patterns. First baselines: buy-and-hold, cash, simple momentum, reversal, breakout, cross-sectional momentum, volatility/liquidity; then news and attention, cross-venue spreads, funding and order-book features where point-in-time data exists.
- Evaluate with temporal train/validation/test, rolling walk-forward, costs, no future information, delisted-asset and survivorship checks where relevant, independent holdout, trial register, DSR/PBO as appropriate. Record negative results.
- Source code and dependencies must have verified redistribution compatibility before copying. Freqtrade GPL-3.0, LEAN/Hummingbot Apache-2.0 and vectorbt version-specific terms require separate checks. Public repository alone is not consent. Prefer original implementations from ideas or isolated adapters with license compliance.
- Rank by net risk-adjusted result, drawdown, robustness across regimes and assets, execution realism, data reliability, runtime and marginal cost. No claims of profit until evidence exists.
- Acceptance: existing tests unchanged; paper-only hard gate; reproducible manifest and commands; source provenance; chronological validation; report including losses and failed trials; no synthetic result masquerading as a live outcome. No real money.
