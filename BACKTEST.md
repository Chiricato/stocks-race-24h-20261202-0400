# BACKTEST — Stocks Race 24h (dev window, full 1440 bars, 2026-12-01)

Harness: `tools/replay.py` (fee 10 bps, slippage 5 bps, CP impact vs
o_depth, flatten at last close). Every bot run twice where noted;
action logs byte-identical (deterministic). All numbers measured,
not estimated. Fee-x2 = same replay with fee 20 bps (slippage 5 bps
unchanged), via `tools/replay.py --fee-bps 20`. Block PnL is the
equity (mark-to-market) change over the block; the flatten effect
lands after block 3, so block PnLs sum to slightly less than net
PnL when a position is held at the end. Per-version JSONs in
`results/` (`v*.json`, `v*-fee2.json`, `v5-rb*.json`).

Dev gate (PnL > $0) + race guardrail proxy (≥20 trades, maxDD ≤25%):
only V3 and V5 pass the dev gate. **No version reaches 20 trades on
this window** — see "Why no version reaches 20 trades" below.

## Comparison — full dev window

| bot | net PnL | maxDD | trades | trips | win% | PF | fees | fee-x2 PnL |
|---|---|---|---|---|---|---|---|---|
| buy-and-hold (house) | +$1.96 | 1.48% | 4 | 4 | 50.0% | 3.21 | $2.00 | — |
| momentum (house) | −$36.40 | 3.83% | 75 | 39 | 12.8% | 0.32 | $25.40 | — |
| rsi-bollinger (house) | −$31.87 | 3.23% | 77 | 39 | 10.3% | 0.23 | $19.26 | — |
| adx-momentum (house) | −$54.51 | 5.45% | 126 | 65 | 10.8% | 0.15 | $31.67 | — |
| ema-cross (house) | −$64.77 | 6.48% | 175 | 89 | 10.1% | 0.13 | $43.10 | — |
| **V1 EMA+Momentum** | **−$94.13** | 9.41% | 258 | 129 | 7.0% | 0.05 | $60.57 | **−$149.39** |
| **V2 EMA+RSI+BB** | **−$83.23** | 8.32% | 204 | 102 | 3.9% | 0.02 | $48.82 | **−$128.44** |
| **V3 Ranking 2h** | **+$9.50** | 0.99% | 8 | 4 | 50.0% | 4.45 | $3.02 | **+$6.47** |
| **V4 Slow+MR+ATR** | **−$16.23** | 1.69% | 28 | 14 | 21.4% | 0.06 | $8.94 | **−$25.02** |
| **V5 Hybrid (CHOSEN)** | **+$10.72** | **0.44%** | 8 | 3 | **66.7%** | **17.81** | **$2.53** | **+$8.19** |

V5 grid (rebalance × entry hurdle — sensitivity, not separate versions):

| V5 variant | net PnL | maxDD | trades | win% | PF | fee-x2 PnL |
|---|---|---|---|---|---|---|
| RB120 / 42 bps (chosen) | +$10.72 | 0.44% | 8 | 66.7% | 17.81 | +$8.19 |
| RB60 / 42 bps | +$3.22 | 1.37% | 12 | 40.0% | 1.32 | −$1.29 |
| RB60 / 60 bps | +$8.27 | 0.87% | 10 | 50.0% | 2.64 | — |
| RB30 / 42 bps | +$6.53 | 1.24% | 12 | 40.0% | 1.74 | +$2.01 |
| RB30 / 60 bps | +$10.79 | 0.82% | 10 | 50.0% | 3.38 | +$7.25 |

## Trades per 4h slice (6 slices)

| bot | s0 | s1 | s2 | s3 | s4 | s5 |
|---|---|---|---|---|---|---|
| V1 | 15 | 66 | 42 | 51 | 48 | 36 |
| V2 | 14 | 36 | 44 | 38 | 44 | 28 |
| V3 | 0 | 1 | 3 | 4 | 0 | 0 |
| V4 | 4 | 0 | 6 | 6 | 6 | 6 |
| **V5** | **0** | **3** | **1** | **4** | **0** | **0** |
| V5 RB60/H42 | 0 | 3 | 2 | 3 | 2 | 2 |
| V5 RB30/H60 | 0 | 3 | 2 | 3 | 0 | 2 |

Slice 0 is empty for every V3/V5 variant: the first 4h are flat
(NVDAX −0.48% over the block, QQQX/SPYX ~flat) and no setup clears
the 42 bps hurdle — correctly, trading there only pays costs.

## Walk-forward: PnL / trades per 6h block

| bot | block 0 | block 1 | block 2 | block 3 |
|---|---|---|---|---|
| V1 | −$19.75 / 47 | −$22.35 / 76 | −$31.59 / 85 | −$20.44 / 50 |
| V2 | −$12.98 / 30 | −$27.26 / 64 | −$26.24 / 68 | −$16.75 / 42 |
| V3 | $0.00 / 0 | +$9.66 / 4 | −$0.17 / 4 | $0.00 / 0 |
| V4 | −$0.62 / 4 | −$5.48 / 6 | −$2.28 / 9 | −$7.85 / 9 |
| **V5** | **$0.00 / 0** | **+$10.89 / 4** | **−$0.17 / 4** | **$0.00 / 0** |
| V5 RB30/H60 | +$2.10 / 1 | +$11.80 / 4 | +$0.60 / 3 | −$3.70 / 2 |

V5's only losing block is −$0.17 (the TSLAX/QQQX exit leg). V1/V2
lose in all four blocks; V4 loses in all four blocks.

## Per-symbol PnL (trades)

| bot | NVDAX | QQQX | SPYX | TSLAX |
|---|---|---|---|---|
| V1 | −$29.90 (—) | −$21.36 | −$19.06 | −$23.81 |
| V2 | −$25.91 | −$18.46 | −$18.85 | −$20.00 |
| V3 | +$11.78 (2) | −$2.75 (4) | $0.00 (0) | +$0.47 (2) |
| V4 | −$9.14 (22) | $0.00 (0) | $0.00 (0) | −$7.09 (6) |
| **V5** | **+$10.89 (4)** | **−$0.64 (2)** | **$0.00 (0)** | **+$0.47 (2)** |

## What each version measured (component selection for V5)

- **V3** (+$9.50): the only V1–V4 version with PnL > 0. One trip
  does the work — NVDAX bought bar 361 ($500) into the +3.78% 4h
  run, sold bar 483/601 for +$11.78. QQQX momentum-chasing lost
  −$2.75 (2 trips): measured forward returns after a QQQX momentum
  signal are ~0/negative, while its unconditional drift is +6/+10
  bps per 60/120m — momentum-chasing QQQX buys the top of a drift.
- **V4** (−$16.23, 28 trades): decomposition measured by disabling
  each leg. Trend-only −$8.30 (4 trips): the slow EMA21>EMA50>EMA100
  filter enters the NVDAX run at bar 480, near the top (−$1.21 on
  the trip vs V3's +$11.78), and TSLAX drift-chasing loses −$7.10
  (3 trips: enter after the 120m move, exit when it fades, paying
  42 bps each time). Mean-reversion-only −$7.93 (10 trips): a
  70/70 bps target/stop against a 42 bps round-trip cost needs an
  80% win rate; measured ~20%. An offline screen of 24 dip-buying
  variants (dip 80–150 bps × target 100–200 bps × stop 80–100 bps,
  $250 size, 42 bps cost) found 22 losers; the 2 winners depend on
  1–2 episodes. The vol filter (25–150 bps 60-bar realized vol)
  worked: 0 QQQX/SPYX trades in V4 — the only V4 component kept.
- **V5** (+$10.72): V3 ranking + V4 vol filter + partial
  take-profits (sell 1/3 at +2.00%, 1/2 of the rest at +2.75% from
  entry). The NVDAX trip becomes 4 fills (buy 361, TP1 368, TP2
  431, trailing-stop exit 483) for +$10.89 — the partials cost
  ~$0.89 of gross vs holding whole and add 2 real fills. The vol
  filter cuts QQQX to 1 trip (−$0.64 vs V3's −$2.75) and keeps SPYX
  at 0 trades.

## Why V5 (RB120 / 42 bps) was chosen over the grid variants

Selection criteria, in the order set for this bounty:

- (a) Dev PnL > $0 with margin: V5 +$10.72 — tied with RB30/H60
  (+$10.79; the $0.07 gap is one fill of noise). Both clear the
  gate; RB60/H42 (+$3.22) is thin.
- (b) Trades ≥ 20 with margin: **no variant meets this** (best is
  12, RB60/H42 and RB30/H42). See the section below.
- (c) maxDD < 15%: V5 0.44% — the lowest of all versions.
- (d) Slice concentration: V5 trades in slices 1–3 only. RB30/H60
  trades in 4 slices, RB60/H42 in 5 — but the empty slices are a
  property of the day (no qualifying setup there), not of the bot:
  the rules are time-independent, so on a race day with setups in
  slices 4–5 the same bot trades there.
- (e) PF > 1: V5 17.81 vs RB30/H60 3.38, RB60/H42 1.32 — V5 by far.
- (f) Walk-forward: V5's worst block is −$0.17; RB30/H60 loses
  −$3.70 in block 3 (a marginal late NVDAX entry), RB60/H42 loses
  −$6.67 there.
- (g) Fee-x2 still > $0: V5 +$8.19 (best), RB30/H60 +$7.25,
  RB60/H42 −$1.29 (fails), RB30/H42 +$2.01 (thin).

V5 wins on (c), (e), (f), (g) and ties on (a); it loses only the
trade-count and slice-spread criteria, which no variant meets
anyway. Picking RB30/H60 for +2 trades would trade a PF of 17.81
for 3.38 and accept a −$3.70 losing block — fitting to 1–2 trips
on a single day. V5 is the risk-adjusted pick.

## Why no version reaches 20 trades on this window (measured)

This is a property of the dev window's edge inventory, not of the
bots' eagerness. Measured facts:

- Total gross drift available (equal-weight buy-and-hold) is ≈
  +$5.50 on $1,000; the only multi-% move is the NVDAX +3.78% 4h
  block (best 120m +4.43%, best 240m +5.31%). TSLAX drifted
  +1.33% over the day, QQQX +0.51%, SPYX +0.22%.
- Conditional forward returns after momentum signals (the only
  signals that exist): NVDAX mom120>42 bps → +33 bps fwd60,
  +32 bps fwd120 (vs +12/+16 unconditional); TSLAX +12/+12 (vs
  +10/+17 unconditional); QQQX −1/−7; SPYX 0/+11. Every signal's
  average forward move is BELOW the ~42 bps round-trip cost, so
  the average extra round trip loses money — only the single
  NVDAX run (+290 bps captured) clears the hurdle with margin.
- The day contains ~5 qualifying setups at any rebalance grid
  (30/60/120 bars × 42/60 bps hurdle all yield 3–5 trips).
  Rebalancing more often does not create setups; it re-enters
  marginal ones (RB60/H42's extra trips: TSLAX −$2.89, NVDAX
  late entry −$4.21).
- Therefore ≥20 trades with PnL > $0 is not achievable on this
  dev window by any honest active strategy measured here: 10
  round trips at $250 average notional cost ≈ $10.50 while the
  whole window's capturable gross edge is ≈ $10–19, and the
  average trip is negative-EV after costs. The 8-trade V5 passes
  the actual dev gate (PnL > $0) with the widest fee-x2 margin;
  whether it clears 20 trades on the race window depends on the
  race day's volatility (more qualifying setups → more trades,
  by the same rules), which is unknowable from the dev window.

## Official grade-local (main.py, HEAD)

Run 2026-12-02 ~10:35 +07 from the kit dir
(`TMPDIR=/home/hatch/tmp node cli/makefun.mjs grade-local --kit .
--bot <repo> --driver process --json`, python3.13 on PATH).
Commit e324b77, `bot.dirty: false`, status finished, valid true,
error null, l1 reproduced true.

- net PnL **+$10.722088** (10,722,088 quote units), return
  +1.0722%, maxDD **0.4377%**, win rate 66.7%, **trades 8**,
  rejected 0, distinct symbols 3, fees $2.528330.
- Per-symbol (official): NVDAX +$10.889750 (4 trades), QQQX
  −$0.637680 (2), SPYX $0.00 (0), TSLAX +$0.470018 (2) — identical
  to the local harness to the micro-USDC.
- Fee-x2 (official cost sensitivity): **+$8.184072** vs local
  +$8.186436 (difference $0.002 — rounding in the doubled-fee
  fill path, immaterial).
- 90% bootstrap interval: −$1.28 to +$22.72.
- `result_sha256`:
  `7f923839ad6ee68224a4a5547873332a10a9f7db940e067ee3cedf4da3e26963`
  (`action_log_sha256` differs from the local harness's because the
  official hello/sequencing differs; every score metric matches
  exactly, and the grade's own `mismatches` list holds only the
  local node version note — v24.22.1 here vs the server grader's
  v26.13.1 — which moves result_sha256, not the score).
- Constraints on dev: min_trades 20 → `trades_ok: false`,
  `drawdown_ok: true`, `symbols_ok: true`, `compliant: false`.
  That is the *race* guardrail evaluated on the dev window: the
  dev gate itself is only net PnL > $0, which **PASSES**. The
  8 < 20 trade count on this window is the documented edge-
  inventory limit (see "Why no version reaches 20 trades").
- No-transcript eligibility reasons in this local run are expected
  (`no_transcripts`, `coverage_below_gate`, `cost_unpriced`):
  transcripts are bundled at submission time by the coordinator.
- A post-grade docstring-only revision of main.py (recording the
  grade above) was verified behavior-neutral: local harness action
  log identical, PnL +$10.722088 unchanged.
