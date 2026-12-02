"""V3 — Multi-Asset Momentum Ranking (stocks race, 1m bars).

Why: on the dev window 1-min EMA/RSI signals churn (V1/V2: 204-258
trades, PF 0.02-0.05) because a round trip costs ~42 bps while 1-min
noise is 1-9 bps/min. Only multi-hour moves clear the cost hurdle:
NVDAX best 120m +4.43% / 240m +5.31%, TSLAX best 120m +2.47%, while
QQQX/SPYX best 60m moves are +0.99%/+0.53% — barely above cost.

Rules (own code; indicators from ../indicators.py):
- RANK all 4 symbols by score = 2*momentum(120) + momentum(60) and
  REBALANCE only every 120 bars (2h), never in between.
- BUY top-1 at 50% of equity and top-2 at 25%, but ONLY when the
  symbol's momentum(120) clears the ~42 bps round-trip hurdle AND
  momentum(60) > 0 AND EMA21 > EMA50 (trend-strength filter). A
  symbol that fails the hurdle is left in cash — QQQX/SPYX usually
  fail it, which is the point: do not pay costs to hold noise.
- HOLD between rebalances. At a rebalance, SELL a held symbol that is
  no longer top-2 or whose momentum(120) fell below 20 bps.
- TRAILING STOP (checked every bar): sell when the close falls below
  the peak close since entry by stop_bps = max(60 bps, 12x ATR14 in
  bps) — ~74 bps on NVDAX, 60 bps floor elsewhere. Wide enough to
  survive 1-min noise (~8x NVDAX 1-min sd), tight enough to exit a
  real reversal hours before the next rebalance.
- Sizing: top-1 50% / top-2 25% of equity, total exposure at most 75%.
  Orders cap slippage at 100 bps. Closed bars only; deterministic;
  no clock, no network, no randomness.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "vendor"))

import makefun_bars
from indicators import Series

MAX_SLIPPAGE_BPS = 100
REBALANCE_BARS = 120          # rebalance every 2h
ENTER_HURDLE = 0.0042         # 42 bps: the round-trip cost hurdle
HOLD_HURDLE = 0.0020          # 20 bps: exit below this at a rebalance
TOP1_BPS = 5000               # 50% of equity
TOP2_BPS = 2500               # 25% of equity
MAX_TOTAL_BPS = 7500          # 75% of equity
STOP_FLOOR_BPS = 60           # trailing-stop floor
STOP_ATR_MULT = 12.0          # trailing stop = max(floor, 12x ATR14)


def stop_bps(s):
    """Trailing-stop distance in bps for this symbol right now."""
    c = s.closes[-1] if s.closes else None
    if c is None or not s.atr:
        return STOP_FLOOR_BPS
    atr_bps = s.atr / c * 10000.0
    return max(STOP_FLOOR_BPS, STOP_ATR_MULT * atr_bps)


def main():
    series = {}
    bars_seen = 0
    peak = {}  # symbol -> highest close seen while holding it

    def on_batch(state, batch):
        nonlocal bars_seen
        for bar in batch["bars"]:
            sym = bar["symbol"]
            s = series.get(sym)
            if s is None:
                s = series[sym] = Series()
            scale = 10 ** 7
            s.push(int(bar["o"]) / scale, int(bar["h"]) / scale,
                   int(bar["l"]) / scale, int(bar["c"]) / scale)
        bars_seen += 1
        if state.warming_up:
            return []
        orders = []
        equity = state.equity
        cash_left = state.cash
        exposure = 0
        for sym, held in state.positions.items():
            exposure += state.value(sym, held.qty)

        # --- trailing stop: checked every bar, only for held symbols ---
        sells = []
        for sym, held in state.positions.items():
            s = series.get(sym)
            if s is None or not s.closes:
                continue
            c = s.closes[-1]
            if sym in peak:
                peak[sym] = max(peak[sym], c)
            else:
                peak[sym] = c
            if c < peak[sym] * (1.0 - stop_bps(s) / 10000.0):
                sells.append({"side": "sell", "symbol": sym, "qty": held.qty,
                              "max_slippage_bps": MAX_SLIPPAGE_BPS})
                exposure -= state.value(sym, held.qty)
                del peak[sym]
        orders.extend(sells)
        held_now = {sym for sym in state.positions
                    if sym not in {o["symbol"] for o in sells}}

        # --- sparse rebalance: every 120 bars only ---
        if bars_seen % REBALANCE_BARS != 0:
            return orders[:state.hello["caps"]["max_orders_per_bar"]]

        ranked = []
        for sym in state.symbols:
            s = series.get(sym)
            if s is None:
                continue
            m60 = s.momentum(60)
            m120 = s.momentum(120)
            if m60 is None or m120 is None:
                continue
            e21, e50 = s.ema21.value, s.ema50.value
            strong = (e21 is not None and e50 is not None and e21 > e50)
            ranked.append((2.0 * m120 + m60, m60, m120, strong, sym))
        ranked.sort(reverse=True)
        top = [r for r in ranked[:2]]

        # Exits at rebalance: held but no longer top-2, or momentum faded.
        for sym in list(held_now):
            keep = False
            for _, m60, m120, strong, tsym in top:
                if tsym == sym and m120 > HOLD_HURDLE:
                    keep = True
            if not keep:
                held = state.positions[sym]
                orders.append({"side": "sell", "symbol": sym, "qty": held.qty,
                               "max_slippage_bps": MAX_SLIPPAGE_BPS})
                exposure -= state.value(sym, held.qty)
                held_now.discard(sym)
                peak.pop(sym, None)

        # Entries at rebalance: top-1 50%, top-2 25%, hurdle-gated.
        for rank, (_, m60, m120, strong, sym) in enumerate(top):
            if sym in held_now:
                continue
            if m120 <= ENTER_HURDLE or m60 <= 0 or not strong:
                continue
            target_bps = TOP1_BPS if rank == 0 else TOP2_BPS
            room_weight = state.weight_room(sym)
            room_total = MAX_TOTAL_BPS * equity // 10000 - exposure
            notional = min(target_bps * equity // 10000,
                           room_weight, room_total, cash_left)
            if notional < int(state.hello["fees"]["min_notional_quote_units"]):
                continue
            orders.append({"side": "buy", "symbol": sym,
                           "notional_quote_units": notional,
                           "max_slippage_bps": MAX_SLIPPAGE_BPS})
            cash_left -= notional
            exposure += notional
            held_now.add(sym)
        return orders[:state.hello["caps"]["max_orders_per_bar"]]

    makefun_bars.run(on_batch)


if __name__ == "__main__":
    main()
