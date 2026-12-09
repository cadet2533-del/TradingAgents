# Binance USD‑M futures research

Source commit `79841d472390f51609f25ce69ff8fb3ee55f0568`. GitHub Actions run `48412027042`.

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
| 1 | ml-catboost-1 | +1.80% | +0.16% | 1.84% | 45.45% | -5.37% | 103 |
| 2 | ml-logistic-3 | -1.59% | -0.15% | 3.57% | 54.55% | -9.98% | 223 |
| 3 | ml-logistic-5 | +4.60% | +0.41% | 4.44% | 36.36% | -9.81% | 270 |
| 4 | ml-logistic-15 | +4.15% | +0.37% | 4.55% | 36.36% | -7.53% | 192 |
| 5 | ml-lightgbm-3 | -8.77% | -0.83% | 9.13% | 9.09% | -9.63% | 202 |
| 6 | burst-30-short | -6.51% | -0.61% | 10.00% | 9.09% | -9.93% | 337 |
| 7 | outside-30-short | -6.98% | -0.66% | 10.00% | 9.09% | -9.94% | 619 |
| 8 | expansion-30-long | -8.79% | -0.83% | 10.00% | 9.09% | -9.70% | 558 |
| 9 | expansion-30-short | -8.00% | -0.75% | 10.00% | 0.00% | -8.73% | 559 |
| 10 | inside-30-short | -9.01% | -0.85% | 10.00% | 0.00% | -10.00% | 434 |
| 11 | burst-15-long | -9.47% | -0.90% | 10.00% | 0.00% | -10.00% | 341 |
| 12 | outside-15-long | -9.55% | -0.91% | 10.00% | 0.00% | -9.85% | 413 |
| 13 | ml-catboost-3 | -9.55% | -0.91% | 10.00% | 0.00% | -9.73% | 419 |
| 14 | streak-30-short | -9.86% | -0.94% | 10.00% | 0.00% | -9.88% | 344 |
| 15 | channel-30-short | -7.17% | -0.67% | 10.00% | 9.09% | -10.00% | 365 |

[All results](report.json) · [all horizons](fixed_horizons.json) · [archive manifest](manifest.json) · [chart agent evidence](charts)
