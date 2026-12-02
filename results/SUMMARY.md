# Dev-window results (full 1440 bars, 2026-12-01) — local replay harness

Harness: `tools/replay.py` (fee 10 bps, slippage 5 bps, CP impact vs
o_depth, flatten at last close). Every bot run twice; action logs
byte-identical in all cases (deterministic = true). All numbers are
measured, not estimated. Block PnL is the equity (mark-to-market) change
over the block; the flatten effect lands after block 3, so block PnLs sum
to slightly less than net PnL when a position is held at the end.

## Comparison

| bot | net PnL | maxDD | trades | trips | win% | PF | fees |
|---|---|---|---|---|---|---|---|
| buy-and-hold (house) | **+$1.96** | 1.48% | 4 | 4 | 50.0% | 3.21 | $2.00 |
| momentum (house) | −$36.40 | 3.83% | 75 | 39 | 12.8% | 0.32 | $25.40 |
| rsi-bollinger (house) | −$31.87 | 3.23% | 77 | 39 | 10.3% | 0.23 | $19.26 |
| adx-momentum (house) | −$54.51 | 5.45% | 126 | 65 | 10.8% | 0.15 | $31.67 |
| ema-cross (house) | −$64.77 | 6.48% | 175 | 89 | 10.1% | 0.13 | $43.10 |
| **V1 EMA+Momentum** | **−$94.13** | 9.41% | 258 | 129 | 7.0% | 0.05 | $60.57 |
| **V2 EMA+RSI+BB** | **−$83.23** | 8.32% | 204 | 102 | 3.9% | 0.02 | $48.82 |

Dev gate (PnL > $0): only buy-and-hold passes — but with 4 trades it
fails the race guardrail (≥20 trades, maxDD ≤25%). All other bots pass
the trade count but fail the gate. No rejected orders anywhere.

## Trades per 4h slice (6 slices)

| bot | s0 | s1 | s2 | s3 | s4 | s5 |
|---|---|---|---|---|---|---|
| buy-and-hold | 4 | 0 | 0 | 0 | 0 | 0 |
| momentum | 15 | 12 | 18 | 10 | 10 | 10 |
| rsi-bollinger | 16 | 6 | 15 | 18 | 14 | 8 |
| adx-momentum | 20 | 14 | 24 | 25 | 26 | 17 |
| ema-cross | 22 | 21 | 35 | 40 | 29 | 28 |
| V1 | 15 | 66 | 42 | 51 | 48 | 36 |
| V2 | 14 | 36 | 44 | 38 | 44 | 28 |

V1/V2 trade in every slice (no dead slice), but the volume is churn, not
edge: slice 1 (the +3.7% NVDAX run-up) is V1's busiest slice (66 trades)
yet block 1 still loses −$22.35 — the bot buys late and sells on every
1-min momentum dip.

## Walk-forward: PnL / trades per 6h block

| bot | block 0 | block 1 | block 2 | block 3 |
|---|---|---|---|---|
| buy-and-hold | −$1.43 / 4 | +$15.93 / 0 | −$0.90 / 0 | −$9.85 / 0 |
| momentum | −$12.67 / 21 | +$3.62 / 24 | −$9.02 / 16 | −$16.56 / 14 |
| rsi-bollinger | −$8.71 / 20 | +$1.07 / 17 | −$7.48 / 22 | −$16.32 / 18 |
| adx-momentum | −$12.44 / 26 | −$5.45 / 32 | −$20.82 / 37 | −$14.12 / 31 |
| ema-cross | −$16.74 / 38 | −$5.18 / 40 | −$25.52 / 56 | −$16.10 / 41 |
| V1 | −$19.75 / 47 | −$22.35 / 76 | −$31.59 / 85 | −$20.44 / 50 |
| V2 | −$12.98 / 30 | −$27.26 / 64 | −$26.24 / 68 | −$16.75 / 42 |

Losses in all four blocks for V1/V2: not an overfit-to-one-stretch
problem — the 1-min crossover approach loses everywhere on this window.
The only winning block anywhere is block 1 (buy-and-hold +$15.93, riding
the NVDAX +3.7% slice-1 run-up; momentum +$3.62, rsi-bollinger +$1.07).

## Per-symbol PnL (V1 / V2)

V1: NVDAX −$29.90, QQQX −$21.36, SPYX −$19.06, TSLAX −$23.81.
V2: NVDAX −$25.91, QQQX −$18.46, SPYX −$18.85, TSLAX −$20.00.
Losses are spread across all four assets — no single-asset problem.

## Part 2: V3–V5 (full dev window + fee-x2 + walk-forward)

| bot | net PnL | maxDD | trades | trips | win% | PF | fees | fee-x2 |
|---|---|---|---|---|---|---|---|---|
| **V3 Ranking 2h** | **+$9.50** | 0.99% | 8 | 4 | 50.0% | 4.45 | $3.02 | +$6.47 |
| **V4 Slow+MR+ATR** | **−$16.23** | 1.69% | 28 | 14 | 21.4% | 0.06 | $8.94 | −$25.02 |
| **V5 Hybrid (CHOSEN)** | **+$10.72** | **0.44%** | 8 | 3 | 66.7% | **17.81** | **$2.53** | **+$8.19** |
| V5 RB60/H42 | +$3.22 | 1.37% | 12 | 5 | 40.0% | 1.32 | $4.54 | −$1.29 |
| V5 RB60/H60 | +$8.27 | 0.87% | 10 | 4 | 50.0% | 2.64 | $3.54 | — |
| V5 RB30/H42 | +$6.53 | 1.24% | 12 | 5 | 40.0% | 1.74 | $4.55 | +$2.01 |
| V5 RB30/H60 | +$10.79 | 0.82% | 10 | 4 | 50.0% | 3.38 | $3.55 | +$7.25 |

V5 = V3 ranking/2h rebalance/42bp hurdle/ATR trailing stop + V4
vol filter (25–150 bps realized vol, excludes QQQX/SPYX noise) +
partial take-profits (1/3 at +2.00%, 1/2 of rest at +2.75%).
Dropped after measurement: V4 slow EMA100 trend (enters the NVDAX
run at bar 480, near the top; trend-only −$8.30) and V4 mean
reversion (70/70 target/stop vs 42 bps cost needs 80% win rate,
got ~20%; MR-only −$7.93; offline dip screen 22/24 variants lose).

Trades per 4h slice: V3 [0,1,3,4,0,0]; V4 [4,0,6,6,6,6];
V5 [0,3,1,4,0,0]; V5 RB60/H42 [0,3,2,3,2,2]; V5 RB30/H60
[0,3,2,3,0,2]. Slice 0 empty for all V3/V5 variants (flat first
4h, no setup clears the hurdle).

Walk-forward blocks: V3 [0.00, +9.66, −0.17, 0.00];
V4 [−0.62, −5.48, −2.28, −7.85];
V5 [0.00, +10.89, −0.17, 0.00] (worst block −$0.17);
V5 RB30/H60 [+2.10, +11.80, +0.60, −3.70].

Per-symbol PnL: V3 NVDAX +$11.78 / QQQX −$2.75 / TSLAX +$0.47;
V4 NVDAX −$9.14 / TSLAX −$7.09; V5 NVDAX +$10.89 (4 trades:
buy 361, TP1 368, TP2 431, trailing exit 483) / QQQX −$0.64 /
TSLAX +$0.47, SPYX $0.00 everywhere in V3–V5.

**Trade-count caveat (measured, not assumed): no version reaches
20 trades on this window (best 12, and that variant fails fee-x2).
The window holds ~5 qualifying setups; average forward move after
a momentum signal (+12–33 bps) is below the ~42 bps round-trip
cost. V5 passes the actual dev gate (PnL > $0) with the best
risk-adjusted numbers (lowest maxDD 0.44%, highest PF 17.81, best
fee-x2 +$8.19, no losing walk-forward block worse than −$0.17).
Full reasoning: `BACKTEST.md`.

- 1-min bars are mostly noise (QQQX/SPYX sd 1–2 bps/min, 774–994 flat
  bars of 1440). A round trip costs ~42 bps, so a signal must catch a
  >42 bps move to break even; 1-min EMA crosses do not.
- V2's RSI filter helps a little (−$83 vs −$94) by cutting 54 trades,
  but the mean-reversion entries (win rate 3.9%) are the worst leg.
- The dev window drifts up only slightly (buy-and-hold +$1.96 on $1,000);
  any strategy that trades actively must first survive the cost hurdle.
- Part 2 direction: far fewer, longer holds (slower trend / wide trailing
  exits), sized to clear ≥20 trades over 24h without churning.
