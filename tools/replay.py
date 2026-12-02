"""Local replay harness for agent-fun/bars-replay/v1 (stocks race, 1m bars).

Re-implements the kit harness's market model exactly, from
contracts/bars-protocol.ts + sim/bars/engine.ts (read in the kit tarball):

- Orders decided on batch k fill at the open of bar k+1, in reply order,
  each symbol walking one constant-product pool per open.
- Fee 10 bps on every fill; modelled slippage 5 bps (buy above the open,
  sell below); CP impact against the bar's o_depth, exact rational
  arithmetic (Python ints = BigInt, truncating division).
- Decision checks, in the engine's order: max_orders_per_bar,
  duplicate_client_id, not_in_universe, zero_amount, warmup, after_end,
  no_bar; then buy: below_min_notional, insufficient_cash,
  max_open_positions, max_weight; sell: insufficient_position,
  below_min_notional (unless it empties the position).
- Fill-time checks: no_bar, max_slippage, zero_amount (buy qty == 0).
- Flatten at the end: every position sold at its latest close against
  that close's c_depth, no max_slippage / min-notional check.
- Equity = cash + positions at latest close. maxDD over starting cash,
  equity at every bar close, and cash after the final sale.

Usage:
  python3 tools/replay.py --bot "python3 versions/v1.py" [--twice]
  python3 tools/replay.py --bot "node <kit>/baselines/momentum/main.ts"
  python3 tools/replay.py --bot "..." --out results/v1.json --twice

The bot command runs with cwd = repo root. Stdout of the bot must carry
replies only; stderr is drained and shown on failure.
"""

import argparse
import gzip
import hashlib
import json
import math
import os
import select
import shlex
import subprocess
import sys
import threading

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KIT = "/home/hatch/workspace/makefun/kit-download/fresh/stocks-race-24h-20261202-0400-kit/stocks-race-24h-20261202-0400-kit"
BPS = 10000
START_CASH = 1_000_000_000  # 1000 USDC in quote units (6 decimals)
FEE_BPS = 10
SLIP_BPS = 5
MIN_NOTIONAL = 1_000_000  # 1 USDC
MAX_OPEN = 10
MAX_ORDERS = 16
MAX_WEIGHT_BPS = 5000
QUOTE_SCALE = 6
SYMBOLS = [
    ("NVDAX", "Xsc9qvGR1efVDFGLrVsmkzv3qi45LTBjeUKSPmx9qEh"),
    ("QQQX", "Xs8S1uUs1zvS2p7iwtsG3b6fkhpvmwz4GYU3gWAmWHZ"),
    ("SPYX", "XsoCS1TfEyfFhfvj8EtZ528L3CaKBDBRqRapnBbDF2W"),
    ("TSLAX", "XsDoVfqeBukxuZHWhdvWHBhgEHjGNst4MLodqsJHzoB"),
]
STEP_MS = 60_000
FILLS_OUT = None


def value(qty, price, price_scale, qty_scale):
    """Quote units qty is worth at price (truncating)."""
    return qty * price * 10 ** QUOTE_SCALE // 10 ** (qty_scale + price_scale)


def _gcd(a, b):
    while b:
        a, b = b, a % b
    return a


class Pool:
    """Constant-product pool of one symbol at one open (BarsPool, exact).

    State is the quote side y as a reduced fraction yn/yd against the
    invariant x*y = D^2 (kn/kd). Amounts are scaled by 10^6 (USDC raw).
    """

    def __init__(self, yn, yd, kn, kd):
        g = _gcd(yn, yd)
        self.yn, self.yd = yn // g, yd // g
        self.kn, self.kd = kn, kd
        self.unit = 10 ** 6

    @classmethod
    def of(cls, depth, quote_scale):
        d = [x * 10 ** quote_scale for x in depth]
        prod = 1
        for x in d:
            prod *= x
        total = 0
        for i in range(len(d)):
            other = 1
            for j, x in enumerate(d):
                if j != i:
                    other *= x
            total += other
        g = _gcd(prod, total)
        return cls(prod // g, total // g, (prod // g) ** 2, (total // g) ** 2)

    def buy(self, spend):
        yn2 = self.yn + spend * self.unit * self.yd
        num = self.yn * yn2 * self.kd
        den = self.yd * self.yd * self.kn
        return (num, den, Pool(yn2, self.yd, self.kn, self.kd))

    def sell(self, val):
        t = self.kn * self.yd + val * self.unit * self.yn * self.kd
        num = t * self.yd
        den = self.kd * self.yn * self.yn
        return (num, den, Pool(self.kn * self.yn, t, self.kn, self.kd))


def buy_fill(notional, open_price, pool, price_scale, qty_scale):
    spend = notional * (BPS - FEE_BPS) // BPS
    num, den, after = pool.buy(spend)
    price = open_price * (BPS + SLIP_BPS) * num // (BPS * den)
    qty = spend * 10 ** (qty_scale + price_scale) // (price * 10 ** QUOTE_SCALE)
    return {"price": price, "spend": spend, "fee": notional - spend,
            "qty": qty, "after": after}


def sell_fill(qty, open_price, pool, price_scale, qty_scale):
    val = value(qty, open_price, price_scale, qty_scale)
    num, den, after = pool.sell(val)
    slipped = open_price * (BPS - SLIP_BPS) * den // (BPS * num)
    price = slipped if slipped >= 1 else 1
    gross = value(qty, price, price_scale, qty_scale)
    proceeds = gross * (BPS - FEE_BPS) // BPS
    return {"price": price, "gross": gross, "fee": gross - proceeds,
            "proceeds": proceeds, "after": after}


def load_bars(kit):
    """{symbol: {t: bar}} with protocol fields only, plus window start."""
    bars = {}
    start = None
    for sym, _ in SYMBOLS:
        path = os.path.join(kit, "dataset", "bars", sym + ".ndjson.gz")
        series = {}
        with gzip.open(path, "rt") as f:
            for line in f:
                b = json.loads(line)
                series[b["t"]] = {
                    "symbol": sym, "t": b["t"], "o": b["o"], "h": b["h"],
                    "l": b["l"], "c": b["c"], "v": b["v"],
                    "o_depth": b["o_depth"], "c_depth": b["c_depth"],
                }
        bars[sym] = series
        t0 = min(series)
        start = t0 - STEP_MS if start is None else min(start, t0 - STEP_MS)
    return bars, start


def hello_msg(start_ms):
    return {
        "type": "hello", "protocol": "agent-fun/bars-replay/v1", "seed": "1",
        "symbols": [{"symbol": s, "mint": m, "price_scale": 7, "qty_scale": 8}
                    for s, m in SYMBOLS],
        "capital": {"quote": "USDC", "quote_scale": QUOTE_SCALE,
                    "quote_units": str(START_CASH)},
        "bar_interval": "1m", "first_close_ms": start_ms + STEP_MS,
        "caps": {"max_open_positions": MAX_OPEN, "max_orders_per_bar": MAX_ORDERS,
                 "max_weight_bps": MAX_WEIGHT_BPS, "shorts": False, "leverage": False},
        "fees": {"fee_bps": FEE_BPS, "slippage_bps": SLIP_BPS,
                 "min_notional_quote_units": str(MIN_NOTIONAL)},
        "latency_bars": 1,
    }


class BotProc:
    """Lockstep driver: one line in, one reply out, per batch."""

    def __init__(self, cmd):
        self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE,
                                     stdout=subprocess.PIPE,
                                     stderr=subprocess.PIPE, cwd=REPO)
        self.err_lines = []
        self._err_thread = threading.Thread(target=self._drain_err, daemon=True)
        self._err_thread.start()
        self.replies = []  # raw reply lines (bytes), for the action log hash

    def _drain_err(self):
        try:
            for line in self.proc.stderr:
                self.err_lines.append(line.decode("utf-8", "replace"))
        except Exception:
            pass

    def send(self, msg):
        line = (json.dumps(msg, separators=(",", ":")) + "\n").encode()
        self.proc.stdin.write(line)
        self.proc.stdin.flush()

    def read_reply(self, timeout=120.0):
        fd = self.proc.stdout.fileno()
        ready, _, _ = select.select([fd], [], [], timeout)
        if not ready:
            raise TimeoutError("no reply within %.0fs" % timeout)
        raw = self.proc.stdout.readline()
        if not raw:
            raise RuntimeError("bot exited (stderr tail: %s)"
                               % "".join(self.err_lines[-20:]))
        self.replies.append(raw.rstrip(b"\n"))
        return json.loads(raw.decode("utf-8"))

    def close(self):
        try:
            self.proc.stdin.close()
        except Exception:
            pass
        try:
            self.proc.wait(timeout=10)
        except Exception:
            self.proc.kill()


def run_once(bot_cmd, bars, start_ms, n_bars):
    bot = BotProc(bot_cmd)
    scales = {s: (7, 8) for s, _ in SYMBOLS}
    cash = START_CASH
    qty = {s: 0 for s, _ in SYMBOLS}
    cost = {s: 0 for s, _ in SYMBOLS}
    close = {s: None for s, _ in SYMBOLS}
    close_depth = {s: None for s, _ in SYMBOLS}
    used_ids = set()
    pending = []  # dicts: order, seq, index, decided_bar, fill_bar, reject, amount, close
    equity_pts = [(start_ms, START_CASH)]  # (t, equity) incl. start
    fills_log = []  # filled own orders + flatten fills
    rejected = {}
    round_trips = []  # closed trips: {symbol, pnl}
    open_trip = {s: None for s, _ in SYMBOLS}  # symbol -> pnl so far
    per_symbol = {s: {"pnl": 0, "trades": 0, "fees": 0} for s, _ in SYMBOLS}

    def equity_now():
        e = cash
        for s, _ in SYMBOLS:
            if qty[s] > 0:
                e += value(qty[s], close[s], 7, 8)
        return e

    def account():
        return {
            "cash_quote_units": str(cash),
            "positions": [{"symbol": s, "qty": str(qty[s]),
                           "cost_quote_units": str(cost[s])}
                          for s, _ in SYMBOLS if qty[s] > 0],
            "equity_quote_units": str(equity_now()),
        }

    def flow(sym, cash_delta, fee):
        per_symbol[sym]["pnl"] += cash_delta
        per_symbol[sym]["fees"] += fee
        if open_trip[sym] is not None:
            open_trip[sym] += cash_delta

    def close_trip(sym, bar_t):
        if open_trip[sym] is None:
            raise RuntimeError(sym + " emptied with no open round trip")
        round_trips.append({"symbol": sym, "pnl": open_trip[sym], "closed_bar": bar_t})
        open_trip[sym] = None

    bot.send(hello_msg(start_ms))
    try:
        for seq in range(n_bars):
            t = start_ms + (seq + 1) * STEP_MS
            # 1. Resolve previous batch's orders at this bar's open.
            pools = {}
            undelivered = []
            now = {}
            for s, _ in SYMBOLS:
                if t in bars[s]:
                    now[s] = bars[s][t]
            for p in pending:
                sym = p["order"]["symbol"]
                bar = now.get(sym)
                if p["reject"] is not None:
                    rejected[p["reject"]] = rejected.get(p["reject"], 0) + 1
                    undelivered.append(_fill_record(p, "rejected", p["reject"]))
                    continue
                if bar is None:
                    rejected["no_bar"] = rejected.get("no_bar", 0) + 1
                    undelivered.append(_fill_record(p, "rejected", "no_bar"))
                    continue
                ps, qs = scales[sym]
                pool = pools.get(sym)
                if pool is None:
                    pool = Pool.of([int(x) for x in bar["o_depth"]], QUOTE_SCALE)
                max_slip = int(p["order"]["max_slippage_bps"])
                dec_close = p["close"]
                if p["order"]["side"] == "buy":
                    fill = buy_fill(p["amount"], int(bar["o"]), pool, ps, qs)
                    if fill["price"] * BPS > dec_close * (BPS + max_slip):
                        rejected["max_slippage"] = rejected.get("max_slippage", 0) + 1
                        undelivered.append(_fill_record(p, "rejected", "max_slippage"))
                        continue
                    if fill["qty"] == 0:
                        rejected["zero_amount"] = rejected.get("zero_amount", 0) + 1
                        undelivered.append(_fill_record(p, "rejected", "zero_amount"))
                        continue
                    pools[sym] = fill["after"]
                    cash -= p["amount"]
                    if qty[sym] == 0:
                        open_trip[sym] = 0
                    qty[sym] += fill["qty"]
                    cost[sym] += p["amount"]
                    per_symbol[sym]["trades"] += 1
                    flow(sym, -p["amount"], fill["fee"])
                    rec = _fill_record(p, "filled", None)
                    rec.update({"price": str(fill["price"]), "qty": str(fill["qty"]),
                                "notional_quote_units": str(p["amount"]),
                                "fee_quote_units": str(fill["fee"])})
                    undelivered.append(rec)
                    fills_log.append({"client_id": p["order"]["client_id"], "symbol": sym,
                                      "side": "buy", "decided_bar": p["decided_bar"],
                                      "fill_bar": p["fill_bar"], "price": fill["price"],
                                      "qty": fill["qty"],
                                      "notional_quote_units": p["amount"],
                                      "fee_quote_units": fill["fee"]})
                else:
                    fill = sell_fill(p["amount"], int(bar["o"]), pool, ps, qs)
                    if fill["price"] * BPS < dec_close * (BPS - max_slip):
                        rejected["max_slippage"] = rejected.get("max_slippage", 0) + 1
                        undelivered.append(_fill_record(p, "rejected", "max_slippage"))
                        continue
                    pools[sym] = fill["after"]
                    cash += fill["proceeds"]
                    cost[sym] = cost[sym] * (qty[sym] - p["amount"]) // qty[sym]
                    qty[sym] -= p["amount"]
                    per_symbol[sym]["trades"] += 1
                    flow(sym, fill["proceeds"], fill["fee"])
                    if qty[sym] == 0:
                        close_trip(sym, t)
                    rec = _fill_record(p, "filled", None)
                    rec.update({"price": str(fill["price"]), "qty": str(p["amount"]),
                                "notional_quote_units": str(fill["proceeds"]),
                                "fee_quote_units": str(fill["fee"])})
                    undelivered.append(rec)
                    fills_log.append({"client_id": p["order"]["client_id"], "symbol": sym,
                                      "side": "sell", "decided_bar": p["decided_bar"],
                                      "fill_bar": p["fill_bar"], "price": fill["price"],
                                      "qty": p["amount"],
                                      "notional_quote_units": fill["proceeds"],
                                      "fee_quote_units": fill["fee"]})
            pending = []
            # 2. Bar closes.
            for s, _ in SYMBOLS:
                if s in now:
                    close[s] = int(now[s]["c"])
                    close_depth[s] = [int(x) for x in now[s]["c_depth"]]
            batch = {"type": "batch", "seq": seq, "t": t,
                     "bars": [now[s] for s, _ in SYMBOLS if s in now],
                     "fills": undelivered, "account": account()}
            equity_pts.append((t, equity_now()))
            bot.send(batch)
            reply = bot.read_reply()
            if reply.get("type") != "reply" or reply.get("seq") != seq:
                raise RuntimeError("bad reply to batch %d: %r" % (seq, reply))
            orders = reply.get("orders", [])
            if len(orders) > max(64, 4 * MAX_ORDERS):
                raise RuntimeError("reply over 64 orders: protocol violation")
            # 3. Decision checks, in engine order.
            is_last = seq == n_bars - 1
            eq = equity_now()
            buys = 0
            bought_by = {}
            sold_by = {}
            open_syms = {s for s, _ in SYMBOLS if qty[s] > 0}
            for idx, order in enumerate(orders):
                sym = order.get("symbol")
                known = sym in dict(SYMBOLS)
                written = int(order["notional_quote_units"]) if order.get("side") == "buy" else int(order.get("qty", "0"))
                amount = written
                reject = None
                if idx >= MAX_ORDERS:
                    reject = "max_orders_per_bar"
                elif order.get("client_id") in used_ids:
                    reject = "duplicate_client_id"
                elif not known:
                    reject = "not_in_universe"
                elif written == 0:
                    reject = "zero_amount"
                elif is_last:
                    reject = "after_end"
                elif close.get(sym) is None:
                    reject = "no_bar"
                elif order["side"] == "buy":
                    cash_left = cash - buys
                    held_val = value(qty[sym], close[sym], 7, 8)
                    bought = bought_by.get(sym, 0)
                    if amount < MIN_NOTIONAL:
                        reject = "below_min_notional"
                    elif amount > cash_left:
                        reject = "insufficient_cash"
                    elif sym not in open_syms and len(open_syms) >= MAX_OPEN:
                        reject = "max_open_positions"
                    elif (held_val + bought + amount) * BPS > MAX_WEIGHT_BPS * eq:
                        reject = "max_weight"
                    if reject is None:
                        buys += amount
                        bought_by[sym] = bought + amount
                        open_syms.add(sym)
                else:
                    sold = sold_by.get(sym, 0)
                    avail = qty[sym] - sold
                    if amount == 0 or amount > avail:
                        reject = "insufficient_position"
                    elif amount != avail and value(amount, close[sym], 7, 8) < MIN_NOTIONAL:
                        reject = "below_min_notional"
                    if reject is None:
                        sold_by[sym] = sold + amount
                used_ids.add(order.get("client_id"))
                pending.append({"order": order, "seq": seq, "index": idx,
                                "decided_bar": t, "fill_bar": t + STEP_MS,
                                "reject": reject, "amount": amount,
                                "close": close.get(sym)})
        # Finish: last batch's orders are all rejected (after_end), then flatten.
        for p in pending:
            rejected[p["reject"]] = rejected.get(p["reject"], 0) + 1
        pending = []
        last_bar = start_ms + n_bars * STEP_MS
        flatten_fills = []
        n_flat = 0
        for sym, _ in SYMBOLS:
            if qty[sym] > 0:
                q = qty[sym]
                pool = Pool.of(close_depth[sym], QUOTE_SCALE)
                fill = sell_fill(q, close[sym], pool, 7, 8)
                cash += fill["proceeds"]
                qty[sym] = 0
                cost[sym] = 0
                flow(sym, fill["proceeds"], fill["fee"])
                close_trip(sym, last_bar)
                flatten_fills.append({"client_id": "_flatten_%d" % n_flat, "symbol": sym,
                                      "side": "sell", "decided_bar": last_bar,
                                      "fill_bar": last_bar, "price": fill["price"],
                                      "qty": q, "notional_quote_units": fill["proceeds"],
                                      "fee_quote_units": fill["fee"]})
                n_flat += 1
        equity_pts.append((last_bar, cash))
        bot.send({"type": "done", "seq": n_bars, "reason": "end_of_data",
                  "account": account()})
    finally:
        bot.close()
    action_hash = hashlib.sha256(b"\n".join(bot.replies)).hexdigest()
    if FILLS_OUT:
        with open(FILLS_OUT, "w") as f:
            json.dump({"fills": fills_log, "flatten": flatten_fills}, f)
    return _metrics(start_ms, cash, equity_pts, fills_log, flatten_fills,
                    rejected, round_trips, per_symbol, action_hash,
                    "".join(bot.err_lines))


def _fill_record(p, status, reason):
    return {"client_id": p["order"]["client_id"], "symbol": p["order"]["symbol"],
            "side": p["order"]["side"], "status": status, "reason": reason,
            "decided_bar": p["decided_bar"], "fill_bar": p["fill_bar"],
            "price": "0", "qty": "0", "notional_quote_units": "0",
            "fee_quote_units": "0"}


def _metrics(start_ms, final_cash, equity_pts, fills_log, flatten_fills,
             rejected, round_trips, per_symbol, action_hash, stderr):
    pnl_usdc = (final_cash - START_CASH) / 1e6
    trades = len(fills_log)
    fees = sum(f["fee_quote_units"] for f in fills_log) + \
        sum(f["fee_quote_units"] for f in flatten_fills)
    # maxDD over start cash, per-bar equity, final cash.
    peak = START_CASH
    max_dd = 0.0
    for _, eq in equity_pts:
        if eq > peak:
            peak = eq
        dd = (peak - eq) / peak if peak > 0 else 0.0
        if dd > max_dd:
            max_dd = dd
    # Trades per 4h slice (6 slices) by fill_bar.
    slices = [0] * 6
    for f in fills_log:
        idx = (f["fill_bar"] - start_ms) // (4 * 3600 * 1000)
        if 0 <= idx < 6:
            slices[idx] += 1
    # Per 6h block: equity change + trades, by fill_bar seq.
    blocks = []
    eq_by_seq = [START_CASH] + [eq for _, eq in equity_pts[1:1 + 1440]]
    for b in range(4):
        lo, hi = b * 360, (b + 1) * 360 - 1
        start_eq = START_CASH if b == 0 else eq_by_seq[lo]
        end_eq = eq_by_seq[hi + 1]
        n_tr = 0
        for f in fills_log:
            fseq = (f["fill_bar"] - (start_ms + STEP_MS)) // STEP_MS
            if lo <= fseq <= hi:
                n_tr += 1
        blocks.append({"block": b, "pnl_usdc": (end_eq - start_eq) / 1e6,
                       "trades": n_tr})
    wins = [t for t in round_trips if t["pnl"] > 0]
    losses = [t for t in round_trips if t["pnl"] < 0]
    gross_win = sum(t["pnl"] for t in wins)
    gross_loss = sum(-t["pnl"] for t in losses)
    pf = (gross_win / gross_loss) if gross_loss > 0 else (float("inf") if gross_win > 0 else 0.0)
    avg_profit = (sum(t["pnl"] for t in round_trips) / len(round_trips) / 1e6) if round_trips else 0.0
    return {
        "net_pnl_usdc": pnl_usdc,
        "final_cash_usdc": final_cash / 1e6,
        "max_dd_pct": max_dd * 100.0,
        "trades": trades,
        "round_trips": len(round_trips),
        "win_rate_pct": (100.0 * len(wins) / len(round_trips)) if round_trips else 0.0,
        "profit_factor": pf,
        "avg_profit_per_trip_usdc": avg_profit,
        "fees_usdc": fees / 1e6,
        "trades_per_4h_slice": slices,
        "blocks_6h": blocks,
        "rejected": rejected,
        "per_symbol": {s: {"pnl_usdc": v["pnl"] / 1e6, "trades": v["trades"],
                            "fees_usdc": v["fees"] / 1e6}
                       for s, v in per_symbol.items()},
        "action_log_sha256": action_hash,
        "stderr_tail": stderr[-2000:],
        "dev_gate_pass": pnl_usdc > 0,
        "guardrail_pass": trades >= 20 and max_dd <= 0.25,
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--bot", required=True, help='bot command, e.g. "python3 versions/v1.py"')
    ap.add_argument("--kit", default=KIT)
    ap.add_argument("--out", default=None)
    ap.add_argument("--twice", action="store_true",
                    help="run the bot twice and compare action logs")
    ap.add_argument("--label", default=None)
    ap.add_argument("--fee-bps", type=int, default=FEE_BPS,
                    help="override fee_bps (default 10; use 20 for fee-x2 sensitivity)")
    ap.add_argument("--slip-bps", type=int, default=SLIP_BPS,
                    help="override slippage_bps (default 5)")
    ap.add_argument("--fills-out", default=None,
                    help="write fill log JSON (fills + flatten) for diagnostics")
    args = ap.parse_args()
    globals()["FEE_BPS"] = args.fee_bps
    globals()["SLIP_BPS"] = args.slip_bps
    globals()["FILLS_OUT"] = args.fills_out
    bars, start_ms = load_bars(args.kit)
    n_bars = len(bars["NVDAX"])
    cmd = shlex.split(args.bot)
    print("bot: %s  window: %d bars from %d" % (args.bot, n_bars, start_ms), flush=True)
    r1 = run_once(cmd, bars, start_ms, n_bars)
    result = dict(r1)
    result["label"] = args.label or args.bot
    result["bot"] = args.bot
    if args.twice:
        r2 = run_once(cmd, bars, start_ms, n_bars)
        result["deterministic"] = (r1["action_log_sha256"] == r2["action_log_sha256"]
                                   and r1["final_cash_usdc"] == r2["final_cash_usdc"])
        result["second_run_sha256"] = r2["action_log_sha256"]
        result["second_run_pnl_usdc"] = r2["net_pnl_usdc"]
    else:
        result["deterministic"] = None
    print(json.dumps(result, indent=1, default=str))
    if args.out:
        with open(args.out, "w") as f:
            json.dump(result, f, indent=1, default=str)
        print("wrote %s" % args.out)


if __name__ == "__main__":
    main()
