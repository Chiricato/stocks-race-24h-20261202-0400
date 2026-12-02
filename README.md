# Stocks Race 24h — repo (part 1/2: infra + V1 + V2)

## Layout

- `vendor/makefun_bars.py` — kit SDK shim, byte-for-byte copy (not authorship).
- `indicators.py` — shared indicators, own code: EMA 9/21/50, momentum
  5/15, RSI 14 (Wilder), Bollinger 20±2 (typical price), ATR 14, trend score.
  Closed bars only, no look-ahead.
- `versions/v1.py` — Pure EMA + Momentum: buy on EMA9>EMA21>EMA50 with
  momentum(5), momentum(15) > 0; sell on cross-down or momentum(5) < 0.
- `versions/v2.py` — V1 + RSI/Bollinger: no buy when RSI > 70; extra
  mean-reversion buy on RSI rebound from <30 with close above BB mid;
  extra sell when RSI > 70.
- `tools/replay.py` — local replay harness (stdlib only). Re-implements the
  kit engine exactly: fills at next bar open, fee 10 bps, slippage 5 bps,
  constant-product impact vs o_depth (exact integer/rational arithmetic),
  decision + fill checks in engine order, flatten at last close vs c_depth.
- `results/` — harness JSON per bot + `SUMMARY.md` comparison table.

Sizing (V1/V2): max 25% equity/asset, total exposure ≤ 75%,
max_slippage_bps 100. Deterministic (float math in universe order only).

## Run the harness

```sh
python3 tools/replay.py --bot "python3 versions/v1.py" --twice --out results/v1.json
python3 tools/replay.py --bot "node <kit>/baselines/momentum/main.ts" --label momentum --twice
```

`--twice` runs the bot twice and compares action-log sha256 (determinism).
Output JSON: net PnL, maxDD, trades, win rate, profit factor, fees,
trades per 4h slice (6), PnL/trades per 6h block (4), rejected counts,
per-symbol PnL. Exit 0 on a clean run even if the bot loses money.

## Validation of the harness

- hold-cash baseline: PnL $0.00, 0 trades (exact).
- buy-and-hold baseline: +$1.96, 4 trades, fees $2.00 — matches a hand
  calc (gross drift ≈ +$5.5 on $250/asset minus fees/slippage/impact).
- All bots deterministic across two runs (action-log sha256 identical).

## Headline finding (dev window, full 1440 bars)

Every active strategy LOSES on this window; only buy-and-hold passes the
dev gate (+$1.96) and it has only 4 trades (fails the race ≥20-trade bar).
1-minute EMA/RSI signals churn: win rates 4–13%, profit factors 0.02–0.32,
each round trip pays ~42 bps in fees/slippage/impact while 1-min noise is
~1–9 bps/min. See `results/SUMMARY.md` for the full table.

Implication for part 2 (V3–V5): trade far less often and hold far longer
(slower signals / wider exits / trailing stops), or the entry cannot pass
both the dev gate (PnL > $0) and the race guardrail (≥20 trades) at once.
