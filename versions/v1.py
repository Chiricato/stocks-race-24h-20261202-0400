"""V1 — Pure EMA + Momentum (stocks race, 1m bars).

Rules (own code; indicators from ../indicators.py):
- BUY a symbol it does not hold when EMA9 > EMA21 > EMA50 and both
  momentum(5) and momentum(15) are positive.
- SELL the whole position when EMA9 crosses back below EMA21, or when
  momentum(5) turns negative.
- Sizing: at most 25% of equity per asset, total exposure at most 75%.
- Orders cap their slippage at 100 bps (1% past the decision close).
- Closed bars only; deterministic; no clock, no network, no randomness.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "vendor"))

import makefun_bars
from indicators import Series

MAX_SLIPPAGE_BPS = 100
MAX_PER_ASSET_BPS = 2500  # 25% of equity
MAX_TOTAL_BPS = 7500      # 75% of equity


def main():
    series = {}

    def on_batch(state, batch):
        for bar in batch["bars"]:
            sym = bar["symbol"]
            s = series.get(sym)
            if s is None:
                s = series[sym] = Series()
            scale = 10 ** 7
            s.push(int(bar["o"]) / scale, int(bar["h"]) / scale,
                   int(bar["l"]) / scale, int(bar["c"]) / scale)
        if state.warming_up:
            return []
        orders = []
        equity = state.equity
        cash_left = state.cash
        # Current exposure (positions at latest close) over equity.
        exposure = 0
        for sym, held in state.positions.items():
            exposure += state.value(sym, held.qty)
        sells = []
        for sym, held in state.positions.items():
            s = series.get(sym)
            if s is None:
                continue
            m5 = s.momentum(5)
            if s.crossed_down() or (m5 is not None and m5 < 0):
                sells.append({"side": "sell", "symbol": sym, "qty": held.qty,
                              "max_slippage_bps": MAX_SLIPPAGE_BPS})
                exposure -= state.value(sym, held.qty)
        orders.extend(sells)
        for sym in state.symbols:
            if sym in state.positions:
                continue
            s = series.get(sym)
            if s is None:
                continue
            m5 = s.momentum(5)
            m15 = s.momentum(15)
            if not s.trend_aligned():
                continue
            if m5 is None or m15 is None or m5 <= 0 or m15 <= 0:
                continue
            room_weight = state.weight_room(sym)
            room_total = MAX_TOTAL_BPS * equity // 10000 - exposure
            notional = min(MAX_PER_ASSET_BPS * equity // 10000,
                          room_weight, room_total, cash_left)
            if notional < int(state.hello["fees"]["min_notional_quote_units"]):
                continue
            orders.append({"side": "buy", "symbol": sym,
                           "notional_quote_units": notional,
                           "max_slippage_bps": MAX_SLIPPAGE_BPS})
            cash_left -= notional
            exposure += notional
        return orders[:state.hello["caps"]["max_orders_per_bar"]]

    makefun_bars.run(on_batch)


if __name__ == "__main__":
    main()
