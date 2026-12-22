#!/usr/bin/env python3
"""Regime-gated EMA trend bot for hourly Solana-universe bars.

Paper trading only (bars-replay/v1). NDJSON on stdin/stdout: one
``hello``, then ``batch`` messages of hourly bars, one ``reply`` with
orders per batch, until ``done``. Deterministic, stdlib only, offline.

Design notes (written for this entry):
  The gate is beating buy-and-hold over a short hourly window, so the
  bot must be invested early and stay invested in an up-tape, yet cut
  exposure when the market leader rolls over. Three candidate families
  were weighed: (1) pure mean reversion -- rejected, it sits in cash
  through a steady grind up and fails the gate exactly then;
  (2) breakout chasing -- rejected, 1-bar fill latency plus per-side
  fees make hourly breakouts whipsaw; (3) trend following with a
  market-regime gate -- chosen.

  - Per symbol: fast/slow EMA spread (5 vs 13 bars) normalised by
    recent volatility, plus distance from the 18-bar high, so a name
    must be both trending and not already exhausted to rank highly.
  - SOL is the regime anchor: its EMA trend scales total exposure
    between 35% (down-regime) and 100% (up-regime).
  - Broad tilted basket (names not in a clear downtrend), dampened
    inverse-volatility weights, 22% cap each.
  - Rebalance every 8 bars with a 5% no-trade band to keep turnover
    (and fees/slippage) low; exits are checked every bar.
  - Early deployment: with almost no history, buy a broad equal-weight
    basket at 70% exposure rather than waiting in cash, then let the
    trend ranking rotate it as bars arrive.
  - Drawdown brake: halve exposure after a 10% peak fall, exit and
    cool down 4 bars after 14%.
  - No lookahead: only closes seen so far are used.
"""
import json
import math
import sys

FAST = 5
SLOW = 13
HIGH_WINDOW = 18
MAX_NAMES = 7
MAX_WEIGHT = 0.22
REBALANCE_EVERY = 8
NO_TRADE_BAND = 0.05
MIN_ORDER_FRAC = 0.025
MIN_NOTIONAL = 1_000_000
MAX_SLIPPAGE_BPS = 100
MAX_ORDERS = 16


def ema(values, span):
    if not values:
        return None
    k = 2.0 / (span + 1.0)
    acc = values[0]
    for v in values[1:]:
        acc = v * k + acc * (1.0 - k)
    return acc


def volatility(closes, window=12):
    rets = []
    for i in range(1, len(closes)):
        if closes[i - 1] > 0 and closes[i] > 0:
            rets.append(math.log(closes[i] / closes[i - 1]))
    tail = rets[-window:]
    if not tail:
        return 0.01
    return max(0.0015, math.sqrt(sum(r * r for r in tail) / len(tail)))


def trend_score(closes):
    """EMA-spread trend strength, vol-normalised; None if too short."""
    if len(closes) < 4:
        return None
    fast = ema(closes, FAST)
    slow = ema(closes, SLOW)
    if not fast or not slow or slow <= 0:
        return None
    spread = math.log(fast / slow)
    vol = volatility(closes)
    score = spread / (vol * math.sqrt(SLOW))
    # Penalise names stretched far above their slow EMA (exhaustion)
    # and reward proximity to the recent high only mildly.
    stretch = math.log(closes[-1] / slow) / (vol * math.sqrt(SLOW))
    if stretch > 2.2:
        score -= 0.35 * (stretch - 2.2)
    window = closes[-HIGH_WINDOW:]
    high = max(window)
    if high > 0:
        score += 0.25 * (1.0 - min(0.25, (high - closes[-1]) / high) / 0.25)
    return score


class Bot:
    def __init__(self):
        self.symbols = []
        self.price_scale = {}
        self.qty_scale = {}
        self.quote_scale = 6
        self.closes = {}
        self.depth = {}
        self.peak_equity = None
        self.cooldown_until = -1
        self.counter = 0
        self.peak_close = {}

    def order_id(self, seq):
        self.counter += 1
        return "r%d-%d" % (seq, self.counter)

    def position_value(self, pos):
        sym = pos["symbol"]
        hist = self.closes.get(sym) or []
        if not hist or hist[-1] <= 0:
            return float(pos.get("cost_quote_units", 0))
        qty = int(pos["qty"]) / (10 ** self.qty_scale.get(sym, 0))
        price = hist[-1] / (10 ** self.price_scale.get(sym, 0))
        return qty * price * (10 ** self.quote_scale)

    def regime_exposure(self):
        sol = self.closes.get("SOL") or []
        score = trend_score(sol)
        if score is None:
            return 0.7
        # Smooth gate: -1 -> 0.40, 0 -> 0.75, +1 -> 1.0 (clamped).
        return max(0.40, min(1.0, 0.75 + 0.35 * score))

    def targets(self, seq):
        scored = {}
        for sym in self.symbols:
            s = trend_score(self.closes.get(sym, []))
            if s is not None:
                scored[sym] = s
        if not scored:
            # No usable history yet: broad basket, capped per name.
            names = [s for s in self.symbols if self.closes.get(s)]
            if not names:
                return {}, scored
            w = min(MAX_WEIGHT, 0.85 / len(names))
            return {s: w for s in names}, scored
        ranked = sorted(scored.items(), key=lambda kv: (-kv[1], kv[0]))
        # Broad tilted basket: keep every name that is not in a clear
        # downtrend, so an up-tape tracks buy-and-hold plus the tilt
        # instead of rotating out of winners and paying fees.
        chosen = [(s, v) for s, v in ranked[:MAX_NAMES] if v > -0.6]
        if not chosen:
            chosen = ranked[:2]
        exposure = self.regime_exposure()
        if seq < 4:
            exposure = max(exposure, 0.7)
        raw = {}
        for sym, val in chosen:
            inv_vol = 1.0 / math.sqrt(volatility(self.closes[sym]))
            raw[sym] = inv_vol * max(0.35, 1.0 + 0.55 * val)
        total = sum(raw.values())
        out = {}
        for sym, w in raw.items():
            out[sym] = min(MAX_WEIGHT, exposure * w / total)
        return out, scored

    def decide(self, batch):
        seq = int(batch.get("seq", 0))
        account = batch.get("account", {})
        equity = float(account.get("equity_quote_units", 0))
        cash = float(account.get("cash_quote_units", 0))
        positions = {p["symbol"]: p for p in account.get("positions", [])}
        if equity <= 0:
            return []
        if self.peak_equity is None or equity > self.peak_equity:
            self.peak_equity = equity
        drawdown = 1.0 - equity / self.peak_equity if self.peak_equity else 0.0

        orders = []

        def sell(sym, fraction=1.0):
            pos = positions.get(sym)
            if not pos:
                return
            qty = int(pos["qty"])
            sell_qty = qty if fraction >= 1.0 else int(qty * fraction)
            if sell_qty <= 0:
                return
            orders.append({
                "side": "sell",
                "client_id": self.order_id(seq),
                "symbol": sym,
                "qty": str(sell_qty),
                "max_slippage_bps": MAX_SLIPPAGE_BPS,
            })
            if fraction >= 1.0:
                positions.pop(sym, None)
                self.peak_close.pop(sym, None)

        if drawdown >= 0.14 and positions:
            for sym in sorted(list(positions)):
                sell(sym)
            self.cooldown_until = seq + 4
            self.peak_equity = equity
            return orders[:MAX_ORDERS]
        if seq <= self.cooldown_until:
            return []

        targets, scores = self.targets(seq)
        if drawdown >= 0.10:
            targets = {s: w * 0.5 for s, w in targets.items()}

        # Per-bar exits: trend breakdown or trailing fall from peak close.
        for sym in sorted(list(positions)):
            hist = self.closes.get(sym) or []
            if hist:
                peak = max(self.peak_close.get(sym, hist[-1]), hist[-1])
                self.peak_close[sym] = peak
                if hist[-1] < 0.90 * peak:
                    sell(sym)
                    continue
            if scores.get(sym, 0.0) < -1.8:
                sell(sym)

        if positions and seq % REBALANCE_EVERY != 0:
            return orders[:MAX_ORDERS]
        if not targets:
            return orders[:MAX_ORDERS]

        for sym in sorted(list(positions)):
            value = self.position_value(positions[sym])
            current = value / equity
            goal = targets.get(sym, 0.0)
            if goal <= 0.001:
                sell(sym)
            elif current - goal > NO_TRADE_BAND and current > 0:
                sell(sym, fraction=min(1.0, (current - goal) / current))

        spent = 0.0
        for sym in sorted(targets, key=lambda s: (-targets[s], s)):
            if len(orders) >= MAX_ORDERS - 2:
                break
            pos = positions.get(sym)
            current = self.position_value(pos) / equity if pos else 0.0
            gap = targets[sym] - current
            if gap <= 0 or (pos and gap < NO_TRADE_BAND):
                continue
            notional = gap * equity
            if notional < MIN_ORDER_FRAC * equity:
                continue
            depth = self.depth.get(sym)
            if depth:
                notional = min(notional, 0.01 * depth)
            notional = min(notional, max(0.0, cash - spent) * 0.995)
            if notional < MIN_NOTIONAL:
                continue
            spent += notional
            orders.append({
                "side": "buy",
                "client_id": self.order_id(seq),
                "symbol": sym,
                "notional_quote_units": str(int(notional)),
                "max_slippage_bps": MAX_SLIPPAGE_BPS,
            })
        return orders[:MAX_ORDERS]

    def handle(self, msg):
        kind = msg.get("type")
        if kind == "hello":
            self.quote_scale = int(msg.get("capital", {}).get("quote_scale", 6))
            for entry in msg.get("symbols", []):
                sym = entry["symbol"]
                if sym not in self.symbols:
                    self.symbols.append(sym)
                self.price_scale[sym] = int(entry.get("price_scale", 0))
                self.qty_scale[sym] = int(entry.get("qty_scale", 0))
                self.closes.setdefault(sym, [])
            return None
        if kind == "batch":
            for bar in msg.get("bars", []):
                sym = bar["symbol"]
                if sym not in self.closes:
                    self.closes[sym] = []
                    self.symbols.append(sym)
                self.closes[sym].append(float(int(bar["c"])))
                depths = bar.get("c_depth") or []
                if depths:
                    self.depth[sym] = float(int(depths[0]))
            return {"type": "reply", "seq": int(msg.get("seq", 0)),
                    "orders": self.decide(msg)}
        return None


def main():
    bot = Bot()
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        reply = bot.handle(msg)
        if reply is not None:
            sys.stdout.write(json.dumps(reply, separators=(",", ":")) + "\n")
            sys.stdout.flush()
        if msg.get("type") == "done":
            break


if __name__ == "__main__":
    main()
