"""Shared technical indicators for the stocks-race bots (stdlib only).

All indicators run on closed bars only: a bar's values enter the series
when its batch arrives, and signals are read after that update, so no
look-ahead. Prices are floats in USDC per whole token (raw price / 10**7).
EMA seeding follows the usual convention: the first value is the mean of
the first `span` closes, then EMA += 2/(span+1) * (close - EMA).
RSI is Wilder's (first averages are means of the first 14 changes).
Bollinger bands use the typical price (h+l+c)/3 over 20 bars, population
standard deviation, +/-2 sigma. ATR is Wilder's 14-bar average true range.
"""

import math


class Ema:
    """One exponential moving average with mean seeding."""

    def __init__(self, span):
        self.span = span
        self.alpha = 2.0 / (span + 1)
        self._warm = []
        self.value = None

    def push(self, close):
        if self.value is not None:
            self.value += self.alpha * (close - self.value)
            return self.value
        self._warm.append(close)
        if len(self._warm) == self.span:
            self.value = sum(self._warm) / self.span
        return self.value


class Series:
    """Per-symbol indicator state, fed one closed bar at a time."""

    def __init__(self):
        self.closes = []
        self.typical = []
        self.ema9 = Ema(9)
        self.ema21 = Ema(21)
        self.ema50 = Ema(50)
        self.ema100 = Ema(100)
        self.prev_close = None
        self._rsi_first = []
        self._rsi_gain = None
        self._rsi_loss = None
        self.prev_tr = None
        self._atr_first = []
        self.atr = None
        # Previous-bar snapshots, for cross detection.
        self.prev_ema_gap = None  # ema9 - ema21 one bar ago
        self.prev_rsi = None

    def push(self, o, h, l, c):
        """Feed one closed bar. Returns nothing; read properties after."""
        self.prev_ema_gap = self.ema_gap()
        self.prev_rsi = self.rsi()
        self.closes.append(c)
        self.typical.append((h + l + c) / 3.0)
        if len(self.typical) > 20:
            self.typical.pop(0)
        self.ema9.push(c)
        self.ema21.push(c)
        self.ema50.push(c)
        self.ema100.push(c)
        # RSI (Wilder, 14 changes).
        if self.prev_close is not None:
            change = c - self.prev_close
            up = change if change > 0 else 0.0
            down = -change if change < 0 else 0.0
            if self._rsi_gain is None:
                self._rsi_first.append(change)
                if len(self._rsi_first) == 14:
                    self._rsi_gain = sum(x for x in self._rsi_first if x > 0) / 14.0
                    self._rsi_loss = sum(-x for x in self._rsi_first if x < 0) / 14.0
            else:
                self._rsi_gain = (self._rsi_gain * 13.0 + up) / 14.0
                self._rsi_loss = (self._rsi_loss * 13.0 + down) / 14.0
        self.prev_close = c
        # ATR (Wilder, 14 bars). True range needs the previous close.
        if len(self.closes) >= 2:
            prev_c = self.closes[-2]
            tr = max(h - l, abs(h - prev_c), abs(l - prev_c))
            if self.atr is None:
                self._atr_first.append(tr)
                if len(self._atr_first) == 14:
                    self.atr = sum(self._atr_first) / 14.0
            else:
                self.atr = (self.atr * 13.0 + tr) / 14.0

    def ema_gap(self):
        """EMA9 minus EMA21, or None until both are seeded."""
        if self.ema9.value is None or self.ema21.value is None:
            return None
        return self.ema9.value - self.ema21.value

    def crossed_up(self):
        """True on the bar EMA9 crosses above EMA21 (strict, fresh cross)."""
        gap = self.ema_gap()
        if gap is None or self.prev_ema_gap is None:
            return False
        return gap > 0 and self.prev_ema_gap <= 0

    def crossed_down(self):
        """True on the bar EMA9 crosses below EMA21."""
        gap = self.ema_gap()
        if gap is None or self.prev_ema_gap is None:
            return False
        return gap < 0 and self.prev_ema_gap >= 0

    def trend_aligned(self):
        """EMA9 > EMA21 > EMA50 (all seeded)."""
        a, b, c = self.ema9.value, self.ema21.value, self.ema50.value
        if a is None or b is None or c is None:
            return False
        return a > b > c

    def slow_trend(self):
        """EMA21 > EMA50 > EMA100 (all seeded): the slow-trend filter."""
        b, c, d = self.ema21.value, self.ema50.value, self.ema100.value
        if b is None or c is None or d is None:
            return False
        return b > c > d

    def momentum(self, n):
        """Trailing n-bar return (close / close[n bars ago] - 1), or None."""
        if len(self.closes) <= n:
            return None
        old = self.closes[-1 - n]
        if old == 0:
            return None
        return self.closes[-1] / old - 1.0

    def rsi(self):
        """Wilder RSI(14), or None until seeded. 50 when nothing moved."""
        if self._rsi_gain is None or self._rsi_loss is None:
            return None
        moved = self._rsi_gain + self._rsi_loss
        if moved == 0:
            return 50.0
        return 100.0 * self._rsi_gain / moved

    def rsi_rebound(self):
        """True when RSI was <30 last bar and is >=30 now (oversold rebound)."""
        r = self.rsi()
        if r is None or self.prev_rsi is None:
            return False
        return self.prev_rsi < 30.0 <= r

    def bollinger(self):
        """(mid, upper, lower) of the 20-bar typical-price Bollinger bands, or None."""
        if len(self.typical) < 20:
            return None
        mid = sum(self.typical) / 20.0
        var = sum((x - mid) ** 2 for x in self.typical) / 20.0
        sd = math.sqrt(var)
        return (mid, mid + 2.0 * sd, mid - 2.0 * sd)

    def trend_score(self):
        """Simple -3..+3 trend score: EMA alignment, EMA gap sign, momentum 5/15."""
        score = 0
        if self.trend_aligned():
            score += 1
        gap = self.ema_gap()
        if gap is not None and gap > 0:
            score += 1
        m5 = self.momentum(5)
        m15 = self.momentum(15)
        if m5 is not None and m5 > 0:
            score += 0.5
        if m15 is not None and m15 > 0:
            score += 0.5
        return score
