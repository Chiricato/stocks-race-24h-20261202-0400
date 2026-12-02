# Stocks Race 24h — momentum-ranking bot (V5 hybrid)

## Layout

- `main.py` — the submitted entrypoint: V5 (see below), a copy of
  `versions/v5.py` plus a revision recording the official grade.
- `vendor/makefun_bars.py` — kit SDK shim, byte-for-byte copy (not authorship).
- `indicators.py` — shared indicators, own code: EMA 9/21/50/100,
  momentum 5/15/60/120, RSI 14 (Wilder), Bollinger 20±2 (typical
  price), ATR 14, trend score. Closed bars only, no look-ahead.
- `versions/v1.py` — Pure EMA + Momentum.
- `versions/v2.py` — V1 + RSI/Bollinger (incl. mean reversion).
- `versions/v3.py` — Multi-asset momentum ranking, 2h rebalance,
  ATR trailing stop.
- `versions/v4.py` — Slow trend (EMA21/50/100) + deep-dip mean
  reversion + 15-min ATR stops + realized-vol regime filter.
- `versions/v5.py` — Hybrid (the chosen version): V3 ranking +
  V4 vol filter + partial take-profit exits.
- `tools/replay.py` — local replay harness (stdlib only).
  Re-implements the kit engine exactly: fills at next bar open,
  fee 10 bps, slippage 5 bps, constant-product impact vs o_depth
  (exact integer/rational arithmetic), decision + fill checks in
  engine order, flatten at last close vs c_depth. Options:
  `--fee-bps` / `--slip-bps` (fee-x2 sensitivity),
  `--fills-out` (fill log for diagnostics), `--twice`
  (determinism: two runs, action-log sha256 must match).
- `results/` — harness JSON per bot/version/variant + `SUMMARY.md`.
- `BACKTEST.md` — full comparison of all 5 versions + walk-forward
  + 4h slices + fee-x2 sensitivity + why V5 was chosen.

## Strategy (V5, the submitted bot)

1. **Rank** all 4 symbols by `2*momentum(120) + momentum(60)`,
   **rebalance every 120 bars (2h)**.
2. **Enter** top-1 at 50% of equity / top-2 at 25%, only when
   momentum(120) clears the 42 bps round-trip cost hurdle,
   momentum(60) > 0, EMA21 > EMA50, **and** 60-bar realized vol is
   25–150 bps (noise regime / extreme-vol filter — on the dev
   window this admits NVDAX ~73 / TSLAX ~39 bps and skips QQQX
   ~16 / SPYX ~11 bps).
3. **Exit**: trailing stop `max(60 bps, 12x ATR14)` below the peak
   close since entry (checked every bar); at a rebalance, exit a
   holding that left the top-2 or whose momentum(120) fell below
   20 bps; **partial take-profits** — sell 1/3 at +2.00% from
   entry, 1/2 of the rest at +2.75%.
4. Sizing: top-1 50% / top-2 25%, total exposure ≤ 75%. Orders cap
   slippage at 100 bps. Closed bars only; deterministic; no clock,
   no network, no randomness, no files outside the repo.

## Run the harness

```sh
python3 tools/replay.py --bot "python3 versions/v5.py" --twice --out results/v5.json
python3 tools/replay.py --bot "python3 versions/v5.py" --fee-bps 20 --out results/v5-fee2.json
python3 tools/replay.py --bot "node <kit>/baselines/momentum/main.ts" --label momentum --twice
```

`--twice` runs the bot twice and compares action-log sha256
(determinism). Output JSON: net PnL, maxDD, trades, win rate,
profit factor, fees, trades per 4h slice (6), PnL/trades per 6h
block (4), rejected counts, per-symbol PnL. Exit 0 on a clean run
even if the bot loses money.

## Headline results (dev window, full 1440 bars)

| bot | net PnL | maxDD | trades | win% | PF | fee-x2 PnL |
|---|---|---|---|---|---|---|
| V1 EMA+Momentum | −$94.13 | 9.41% | 258 | 7.0% | 0.05 | −$149.39 |
| V2 EMA+RSI+BB | −$83.23 | 8.32% | 204 | 3.9% | 0.02 | −$128.44 |
| V3 Ranking 2h | +$9.50 | 0.99% | 8 | 50.0% | 4.45 | +$6.47 |
| V4 Slow+MR+ATR | −$16.23 | 1.69% | 28 | 21.4% | 0.06 | −$25.02 |
| **V5 Hybrid (chosen)** | **+$10.72** | **0.44%** | **8** | **66.7%** | **17.81** | **+$8.19** |
| buy-and-hold (house) | +$1.96 | 1.48% | 4 | 50.0% | 3.21 | — |

V5 passes the dev gate (PnL > $0) with the widest fee-x2 margin
of any version. **No version reaches 20 trades on this window**
(best is 12, at a PnL cost): the window holds ~5 qualifying
setups and the average momentum signal's forward move (+12–33
bps) is below the ~42 bps round-trip cost — only the single NVDAX
run (+290 bps captured) clears it with margin. See `BACKTEST.md`
for the full evidence and the selection rationale.

## Validation of the harness

- hold-cash baseline: PnL $0.00, 0 trades (exact).
- buy-and-hold baseline: +$1.96, 4 trades, fees $2.00 — matches a hand
  calc (gross drift ≈ +$5.5 on $250/asset minus fees/slippage/impact).
- All bots deterministic across two runs (action-log sha256 identical).
- Official grade-local of `main.py` (Python 3.13, `--driver process`):
  recorded in `BACKTEST.md` and the STATE file.
