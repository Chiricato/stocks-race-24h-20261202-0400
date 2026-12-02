"""V4 — Adaptive Trend + Mean Reversion + ATR Risk (stocks race, 1m bars).

Why: V3 proved the only edge on the dev window is multi-hour moves
(NVDAX +4.43% best 120m, TSLAX +2.47%) while QQQX/SPYX momentum
signals have zero/negative forward returns. V4 adds (a) a slower
trend filter so entries wait for a real trend, (b) deep-dip
mean-reversion only where the data shows a bounce (after a 2h drop
>80-120 bps NVDAX forward 120m averages +41/+54 bps; QQQX dips
+54 bps), and (c) ATR risk sizing/stops plus a volatility regime
filter that keeps the bot out of noise regimes.

Rules (own code; indicators from ../indicators.py):
- VOL FILTER (every entry): 60-bar realized vol (std of 1-min log
  returns x sqrt(60)) must be 25-150 bps. On this window that is
  ~73 bps NVDAX, ~39 bps TSLAX (tradeable) vs ~16 bps QQQX,
  ~11 bps SPYX (noise regime: skipped). No trade in a too-quiet or
  extreme-vol regime.
- TREND BUY (checked every 60 bars): EMA21 > EMA50 > EMA100 and
  momentum(60) > 0 and momentum(120) > 42 bps and RSI <= 70.
  Sizing by ATR risk: risk 2% of equity per trade, size =
  0.02*equity / stop_frac, stop_frac = 2x ATR(15-min resampled);
  capped at 50%/asset, 75% total. (On this window the cap binds:
  a 2% risk over a ~70 bps stop would size >100%.)
- MEAN-REVERSION BUY (checked every bar, it is a one-bar event):
  RSI(14) rebounds from below 25 to >= 25 AND close above the
  Bollinger lower band AND momentum(120) between -250 bps and
  -42 bps (a real 2h dip, not a freefall). Half the trend size
  (cap 25%/asset). Exit at +70 bps target, -70 bps stop, or RSI > 60.
- EXITS (checked every bar): trend positions trail at 2x ATR15m
  below the peak close since entry; at a 60-bar check a trend
  position also exits when the slow trend flips or momentum(120)
  < 0. ATR15m is Wilder's ATR on 15-min resampled bars (a 1-min
  ATR14 is only ~6 bps on NVDAX: a 2x stop on it would be pure
  noise). Before ATR15m seeds (210 bars) the stop falls back to
  80 bps.
- Orders cap slippage at 100 bps. Closed bars only; deterministic;
  no clock, no network, no randomness.
"""

import math
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "vendor"))

import makefun_bars
from indicators import Series

MAX_SLIPPAGE_BPS = 100
CHECK_BARS = 60              # trend entry/exit review every 1h
ENTER_HURDLE = 0.0042         # 42 bps round-trip cost hurdle
RISK_BPS = 200                # 2% of equity risked per trend trade
MAX_PER_ASSET_BPS = 5000      # 50% of equity
MAX_MR_BPS = 2500             # 25% of equity (mean reversion: half size)
MAX_TOTAL_BPS = 7500          # 75% of equity
VOL_MIN_BPS = 25.0            # too quiet = noise regime, skip entries
VOL_MAX_BPS = 150.0           # extreme vol regime, skip entries
ATR_STOP_MULT = 2.0           # trailing stop = 2x ATR15m
FALLBACK_STOP_BPS = 80        # stop before ATR15m seeds
MR_TARGET_BPS = 70
MR_STOP_BPS = 70
MR_DIP_MIN_BPS = -250         # dip deeper than -250 bps in 2h: freefall, skip
MR_DIP_MAX_BPS = -42          # dip shallower than -42 bps: not a dip


class ResampledAtr:
    """Wilder ATR(14) on 15-min bars resampled from 1-min bars."""

    def __init__(self):
        self.buf = []
        self.atr = None
        self._first = []
        self.prev_close = None

    def push(self, o, h, l, c):
        self.buf.append((o, h, l, c))
        if len(self.buf) < 15:
            return
        o15 = self.buf[0][0]
        h15 = max(b[1] for b in self.buf)
        l15 = min(b[2] for b in self.buf)
        c15 = self.buf[-1][3]
        self.buf = []
        if self.prev_close is not None:
            tr = max(h15 - l15, abs(h15 - self.prev_close),
                     abs(l15 - self.prev_close))
            if self.atr is None:
                self._first.append(tr)
                if len(self._first) == 14:
                    self.atr = sum(self._first) / 14.0
            else:
                self.atr = (self.atr * 13.0 + tr) / 14.0
        self.prev_close = c15


def realized_vol_60_bps(s):
    """60-bar realized vol in bps (std of 1-min log returns x sqrt(60))."""
    closes = s.closes
    if len(closes) < 61:
        return None
    rets = [math.log(closes[i] / closes[i - 1])
            for i in range(len(closes) - 60, len(closes))]
    mean = sum(rets) / len(rets)
    var = sum((r - mean) ** 2 for r in rets) / len(rets)
    return math.sqrt(var) * math.sqrt(60.0) * 10000.0


def main():
    series = {}
    atr15 = {}
    bars_seen = 0
    peak = {}       # symbol -> peak close while in a trend position
    entry_ref = {}  # symbol -> decision close at entry (for MR target/stop)
    mode = {}       # symbol -> "trend" | "mr"

    def stop_frac(sym):
        """Trailing-stop distance as a fraction of price."""
        s = series.get(sym)
        a = atr15.get(sym)
        if s is None or not s.closes:
            return FALLBACK_STOP_BPS / 10000.0
        c = s.closes[-1]
        if a is None or a.atr is None or c == 0:
            return FALLBACK_STOP_BPS / 10000.0
        return ATR_STOP_MULT * a.atr / c

    def on_batch(state, batch):
        nonlocal bars_seen
        for bar in batch["bars"]:
            sym = bar["symbol"]
            s = series.get(sym)
            if s is None:
                s = series[sym] = Series()
                atr15[sym] = ResampledAtr()
            scale = 10 ** 7
            o = int(bar["o"]) / scale
            h = int(bar["h"]) / scale
            l = int(bar["l"]) / scale
            c = int(bar["c"]) / scale
            s.push(o, h, l, c)
            atr15[sym].push(o, h, l, c)
        bars_seen += 1
        if state.warming_up:
            return []
        orders = []
        equity = state.equity
        cash_left = state.cash
        exposure = 0
        for sym, held in state.positions.items():
            exposure += state.value(sym, held.qty)

        # --- exits, checked every bar ---
        sells = []
        for sym, held in list(state.positions.items()):
            s = series.get(sym)
            if s is None or not s.closes:
                continue
            c = s.closes[-1]
            m = mode.get(sym)
            if m == "mr":
                ref = entry_ref.get(sym, c)
                r = s.rsi()
                if (c >= ref * (1.0 + MR_TARGET_BPS / 10000.0)
                        or c <= ref * (1.0 - MR_STOP_BPS / 10000.0)
                        or (r is not None and r > 60)):
                    sells.append({"side": "sell", "symbol": sym, "qty": held.qty,
                                  "max_slippage_bps": MAX_SLIPPAGE_BPS})
                    exposure -= state.value(sym, held.qty)
            else:  # trend position: trailing stop vs peak
                if sym in peak:
                    peak[sym] = max(peak[sym], c)
                else:
                    peak[sym] = c
                if c < peak[sym] * (1.0 - stop_frac(sym)):
                    sells.append({"side": "sell", "symbol": sym, "qty": held.qty,
                                  "max_slippage_bps": MAX_SLIPPAGE_BPS})
                    exposure -= state.value(sym, held.qty)
        sold = {o["symbol"] for o in sells}
        orders.extend(sells)
        for sym in sold:
            peak.pop(sym, None)
            entry_ref.pop(sym, None)
            mode.pop(sym, None)
        held_now = {sym for sym in state.positions if sym not in sold}

        # --- trend exits at the 60-bar review ---
        if bars_seen % CHECK_BARS == 0:
            for sym in list(held_now):
                if mode.get(sym) != "trend":
                    continue
                s = series.get(sym)
                m120 = s.momentum(120) if s is not None else None
                if s is None or not s.slow_trend() or (m120 is not None and m120 < 0):
                    held = state.positions[sym]
                    orders.append({"side": "sell", "symbol": sym, "qty": held.qty,
                                   "max_slippage_bps": MAX_SLIPPAGE_BPS})
                    exposure -= state.value(sym, held.qty)
                    held_now.discard(sym)
                    peak.pop(sym, None)
                    entry_ref.pop(sym, None)
                    mode.pop(sym, None)

        # --- entries ---
        def buy(sym, notional, m):
            nonlocal cash_left, exposure
            if sym in held_now:
                return
            s = series[sym]
            room_weight = state.weight_room(sym)
            room_total = MAX_TOTAL_BPS * equity // 10000 - exposure
            amount = min(notional, room_weight, room_total, cash_left)
            if amount < int(state.hello["fees"]["min_notional_quote_units"]):
                return
            orders.append({"side": "buy", "symbol": sym,
                           "notional_quote_units": amount,
                           "max_slippage_bps": MAX_SLIPPAGE_BPS})
            cash_left -= amount
            exposure += amount
            held_now.add(sym)
            mode[sym] = m
            entry_ref[sym] = s.closes[-1]
            peak[sym] = s.closes[-1]

        # Trend entries at the 60-bar review.
        if bars_seen % CHECK_BARS == 0:
            for sym in state.symbols:
                if sym in held_now:
                    continue
                s = series.get(sym)
                if s is None or not s.closes:
                    continue
                vol = realized_vol_60_bps(s)
                if vol is None or vol < VOL_MIN_BPS or vol > VOL_MAX_BPS:
                    continue  # noise regime or extreme regime: no entry
                m60 = s.momentum(60)
                m120 = s.momentum(120)
                r = s.rsi()
                if not s.slow_trend():
                    continue
                if m60 is None or m120 is None or m60 <= 0 or m120 <= ENTER_HURDLE:
                    continue
                if r is not None and r > 70:
                    continue  # never chase overbought
                sf = stop_frac(sym)
                risk_size = RISK_BPS * equity // 10000
                notional = int(risk_size / sf) if sf > 0 else 0
                notional = min(notional, MAX_PER_ASSET_BPS * equity // 10000)
                buy(sym, notional, "trend")

        # Mean-reversion entries every bar (a one-bar rebound event).
        for sym in state.symbols:
            if sym in held_now:
                continue
            s = series.get(sym)
            if s is None or not s.closes:
                continue
            vol = realized_vol_60_bps(s)
            if vol is None or vol < VOL_MIN_BPS or vol > VOL_MAX_BPS:
                continue
            r = s.rsi()
            if r is None or s.prev_rsi is None:
                continue
            if not (s.prev_rsi < 25.0 <= r):
                continue  # not a deep-oversold rebound
            bb = s.bollinger()
            if bb is None or s.closes[-1] <= bb[2]:
                continue  # close must be back above the lower band
            m120 = s.momentum(120)
            if m120 is None:
                continue
            dip_bps = m120 * 10000.0
            if dip_bps < MR_DIP_MIN_BPS or dip_bps > MR_DIP_MAX_BPS:
                continue  # not a dip, or a freefall
            sf = stop_frac(sym)
            risk_size = (RISK_BPS * equity // 10000) // 2  # half risk
            notional = int(risk_size / sf) if sf > 0 else 0
            notional = min(notional, MAX_MR_BPS * equity // 10000)
            buy(sym, notional, "mr")

        return orders[:state.hello["caps"]["max_orders_per_bar"]]

    makefun_bars.run(on_batch)


if __name__ == "__main__":
    main()
