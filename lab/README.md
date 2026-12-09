# AI Trading Lab (experimental, paper only)
TradingAgents in this fork is TypeScript CLI v1.0.2, not the old Python graph. It does research, not order execution. Freqtrade is the separate engine. Baseline is deterministic EMA crossover, NOT AI. LabAgent adds a fail-closed advisory gate. The bridge is experimental and may block all entries if CLI output includes sources or current data is unavailable. No provider keys are needed or requested; use a local Ollama model and isolated CLI configuration. No performance is claimed before successful runs.

## Run locally with Docker
From this directory:
```sh
docker compose pull
docker compose run --rm freqtrade download-data --exchange kraken --pairs BTC/USDT ETH/USDT --timeframes 1h --days 700
docker compose run --rm freqtrade backtesting --config /freqtrade/user_data/config.json --strategy LabBaseline --timerange 20260101-20260701 --enable-protections --cache none
docker compose run --rm freqtrade backtesting --config /freqtrade/user_data/config.json --strategy LabBaseline --timerange 20260701-20261201 --enable-protections --cache none
docker compose up -d
```
Kraken may limit historical OHLCV availability; use supported public trade-history download and conversion or a verified alternate source if necessary. Do not silently substitute synthetic data. Compare baseline and buy-and-hold, report net profit, max drawdown, trade count, profit factor, fees and period. AI gate requires prospective dry-run; never apply today's advice to historical candles. To enable the gate change LabBaseline to LabAgent in compose and run bridge.py hourly with local CLI and Ollama installed. Missing, malformed or stale approval blocks entry. Stop loss is not a guaranteed loss cap. No leverage, no keys, 500 USDT stake, two positions. No continuous host provided.
