# Binance USD‑M futures research

Source commit `dc877c0e93afa4ffefa43de60202ff9f346117ce`. GitHub Actions run `48413558667`.

Period 2023-01-01 to 2026-12-01, UTC end-exclusive. Train 2023–2024, validation 2025, holdout Jan–Nov 2026.

- 470 official ZIPs verified by SHA-256.
- 135 paper strategy variants, including 120 directional hypotheses and 15 trained model variants.
- 0 directional and 0 net-expectation confirmations.
- 0 ranked rows reached 2% geometric monthly return with drawdown at or below 10%. 0 also reached the preliminary Sharpe, profit-factor and positive stress thresholds.

## Acceptance gates

- G0 futures archive coverage PASS. Spot coverage is outside this run.
- G1 net opportunity expectation FAIL under the declared statistical tests.
- G2/G3 no operational approval. The holdout is chronological for these futures hypotheses, but calendar 2026 overlaps prior lab research.
- G4 not run. No continuous paper runner or order-routing feature is enabled.

## Data coverage

| Symbol | Observed minutes | Expected | Funding events | Max funding gap (min) |
|---|---:|---:|---:|---:|
| BTCUSDT | 2,059,200 | 2,059,200 | 4,290 | 480 |
| ETHUSDT | 2,059,200 | 2,059,200 | 4,290 | 480 |
| SOLUSDT | 2,059,200 | 2,059,200 | 4,290 | 480 |
| BNBUSDT | 2,059,200 | 2,059,200 | 4,290 | 480 |
| XRPUSDT | 2,059,200 | 2,059,200 | 4,290 | 480 |

## Top 15 ranked strategies

| Rank | Strategy | Net holdout | Geometric monthly | Max drawdown | Profitable months | Stress | Trades |
|---:|---|---:|---:|---:|---:|---:|---:|
| 1 | ml-logistic-1 | -2.96% | -0.27% | 5.95% | 36.36% | -10.04% | 271 |
| 2 | ml-lightgbm-5 | -5.18% | -0.48% | 6.71% | 45.45% | -10.00% | 352 |
| 3 | ml-catboost-15 | -3.92% | -0.36% | 7.25% | 18.18% | -9.57% | 393 |
| 4 | burst-30-short | -6.21% | -0.58% | 7.98% | 27.27% | -9.40% | 503 |
| 5 | burst-30-long | -6.68% | -0.63% | 6.93% | 27.27% | -9.92% | 427 |
| 6 | ml-lightgbm-1 | -8.12% | -0.77% | 8.73% | 18.18% | -10.00% | 334 |
| 7 | channel-30-long | -8.17% | -0.77% | 10.00% | 9.09% | -9.83% | 616 |
| 8 | outside-30-short | -7.59% | -0.72% | 10.00% | 9.09% | -9.99% | 834 |
| 9 | expansion-30-long | -8.92% | -0.85% | 10.00% | 9.09% | -9.66% | 646 |
| 10 | inside-30-short | -7.38% | -0.69% | 10.00% | 9.09% | -9.42% | 664 |
| 11 | ml-logistic-5 | -9.43% | -0.90% | 10.00% | 36.36% | -10.15% | 636 |
| 12 | pin-15-long | -9.85% | -0.94% | 10.00% | 0.00% | -10.07% | 841 |
| 13 | channel-30-short | -6.95% | -0.65% | 10.00% | 9.09% | -9.56% | 367 |
| 14 | failed-15-long | -9.09% | -0.86% | 10.00% | 0.00% | -9.55% | 816 |
| 15 | exhaust-30-short | -9.23% | -0.88% | 10.00% | 0.00% | -10.00% | 695 |

[All results](report.json) · [all horizons](fixed_horizons.json) · [archive manifest](manifest.json) · [chart agent evidence](charts)
