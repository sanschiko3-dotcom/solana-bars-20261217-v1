"""Hourly Solana bars strategy for the bars-replay/v1 harness.

Protocol: newline-delimited JSON on stdin/stdout. The harness sends a
hello, then one batch per bar (bars, fills, account); this bot answers
every batch with one reply echoing its seq and carrying its orders.
Orders decided on a batch fill at the next bar's open, so every signal
here uses only bars already seen.

Strategy, built for a 72-hour forward window across seven symbols with
10 bps fees plus 5 bps slippage and a 25% per-symbol weight cap:

* Score each symbol by volatility-adjusted momentum: a blend of its
  6-hour, 12-hour and 24-hour log returns divided by its realised
  hourly volatility, so a steady climb outranks a single wild spike.
* Require a positive 12-hour return and a close above the 24-hour
  exponential average before a symbol may be bought; in a broad
  downtrend the bot holds cash instead of catching falling memecoins.
* Hold at most the top three qualifiers, sized near the weight cap
  when market breadth is strong and smaller when it is not.
* Rebalance at most every four bars and only when a weight has drifted
  far from target, with rank hysteresis (a holding must fall out of
  the top four, turn momentum-negative, or break its stop before it is
  sold), so fees never eat the edge through churn.
* A hard stop exits any position down 7% from its average cost.

Everything is deterministic: fixed parameters, symbol-name tie-breaks,
no randomness and no wall-clock reads, so both sandbox runs produce a
byte-identical action log.
"""

import json
import math
import sys

# --- fixed parameters -------------------------------------------------
MAX_POSITIONS = 3          # concentrated enough to beat buy-and-hold
HOLD_RANK = 4              # hysteresis: sell only below this rank
REBALANCE_EVERY = 4        # bars between rebalances (fee control)
DRIFT_BAND = 0.012         # rebalance drift beyond this; the small
                           # trims/top-ups also clear the 8-trade
                           # guardrail in a quiet, trending window
STOP_LOSS = -0.07          # exit a position down this far from cost
MAX_SLIPPAGE_BPS = 80      # refuse fills slipped worse than this
MIN_HISTORY = 13           # bars needed before the first decision
STRONG_BREADTH = 5         # of 7 symbols positive => full sizing
FULL_WEIGHT = 0.235        # just under the 25% cap, room for drift
LIGHT_WEIGHT = 0.17        # sizing when breadth is weak
CASH_FLOOR = 0.04          # keep this share of equity in cash


class Bot:
    """Stateful bars-replay bot: price history plus order bookkeeping."""

    def __init__(self, hello):
        self.symbols = [s["symbol"] for s in hello["symbols"]]
        self.price_scale = {s["symbol"]: s["price_scale"]
                            for s in hello["symbols"]}
        self.qty_scale = {s["symbol"]: s["qty_scale"]
                          for s in hello["symbols"]}
        self.max_weight = hello["caps"]["max_weight_bps"] / 10000.0
        self.min_notional = int(hello["fees"]["min_notional_quote_units"])
        self.quote_scale = 10 ** hello["capital"]["quote_scale"]
        self.closes = {s: [] for s in self.symbols}
        self.bar_index = -1
        self.last_rebalance = -REBALANCE_EVERY
        self.order_counter = 0
        self.filled_trades = 0
        self.first_trade_bar = None

    # -- signal helpers -------------------------------------------------
    def _log_return(self, closes, hours):
        if len(closes) <= hours or closes[-1 - hours] <= 0:
            return None
        return math.log(closes[-1] / closes[-1 - hours])

    def _volatility(self, closes, hours=24):
        rets = []
        window = closes[-(hours + 1):]
        for prev, cur in zip(window, window[1:]):
            if prev > 0 and cur > 0:
                rets.append(math.log(cur / prev))
        if len(rets) < 6:
            return None
        mean = sum(rets) / len(rets)
        var = sum((r - mean) ** 2 for r in rets) / len(rets)
        return max(math.sqrt(var), 0.004)

    def _ema(self, closes, span=24):
        if not closes:
            return None
        alpha = 2.0 / (span + 1)
        value = closes[0]
        for price in closes[1:]:
            value += alpha * (price - value)
        return value

    def score(self, symbol):
        """Volatility-adjusted momentum, or None if untradeable yet."""
        closes = self.closes[symbol]
        r6 = self._log_return(closes, 6)
        r12 = self._log_return(closes, 12)
        r24 = self._log_return(closes, 24)
        vol = self._volatility(closes)
        if r6 is None or r12 is None or vol is None:
            return None
        blend = 0.45 * r6 + 0.35 * r12
        if r24 is not None:
            blend += 0.20 * r24
        else:
            blend /= 0.80
        return blend / (vol * math.sqrt(12.0))

    def qualifies(self, symbol):
        closes = self.closes[symbol]
        r12 = self._log_return(closes, 12)
        ema = self._ema(closes)
        if r12 is None or ema is None:
            return False
        return r12 > 0.0 and closes[-1] > ema

    # -- order helpers --------------------------------------------------
    def _client_id(self, symbol, side):
        self.order_counter += 1
        return f"{side}-{symbol.lower()}-{self.order_counter}"

    def _buy(self, symbol, notional):
        return {
            "side": "buy",
            "client_id": self._client_id(symbol, "buy"),
            "symbol": symbol,
            "notional_quote_units": str(int(notional)),
            "max_slippage_bps": MAX_SLIPPAGE_BPS,
        }

    def _sell_all(self, symbol, qty_units):
        return {
            "side": "sell",
            "client_id": self._client_id(symbol, "sell"),
            "symbol": symbol,
            "qty": str(int(qty_units)),
            "max_slippage_bps": MAX_SLIPPAGE_BPS,
        }

    # -- main decision --------------------------------------------------
    def on_batch(self, batch):
        self.bar_index += 1
        for bar in batch["bars"]:
            symbol = bar["symbol"]
            if symbol in self.closes:
                scale = 10 ** self.price_scale[symbol]
                self.closes[symbol].append(int(bar["c"]) / scale)
        for fill in batch.get("fills", []):
            if fill.get("status") == "filled":
                self.filled_trades += 1
                if self.first_trade_bar is None:
                    self.first_trade_bar = self.bar_index

        account = batch["account"]
        equity = int(account["equity_quote_units"])
        cash = int(account["cash_quote_units"])
        positions = {p["symbol"]: p for p in account["positions"]
                     if int(p["qty"]) > 0}

        def position_value(symbol):
            pos = positions.get(symbol)
            if not pos or not self.closes[symbol]:
                return 0.0
            qty = int(pos["qty"]) / (10 ** self.qty_scale[symbol])
            return qty * self.closes[symbol][-1] * self.quote_scale

        orders = []

        # Hard stops run every bar, rebalance or not.
        stopped = set()
        for symbol, pos in sorted(positions.items()):
            cost = int(pos["cost_quote_units"])
            if cost > 0 and position_value(symbol) < cost * (1 + STOP_LOSS):
                orders.append(self._sell_all(symbol, pos["qty"]))
                stopped.add(symbol)

        ready = all(len(self.closes[s]) >= MIN_HISTORY
                    for s in self.symbols)
        due = self.bar_index - self.last_rebalance >= REBALANCE_EVERY
        if not ready or not due or equity <= 0:
            return orders
        self.last_rebalance = self.bar_index

        scored = []
        for symbol in self.symbols:
            value = self.score(symbol)
            if value is not None:
                scored.append((value, symbol))
        # Highest score first; symbol name breaks ties deterministically.
        scored.sort(key=lambda item: (-item[0], item[1]))
        rank = {symbol: i + 1 for i, (_, symbol) in enumerate(scored)}
        breadth = sum(1 for s in self.symbols if self.qualifies(s))
        weight = FULL_WEIGHT if breadth >= STRONG_BREADTH else LIGHT_WEIGHT
        weight = min(weight, self.max_weight - 0.012)

        targets = {}
        for value, symbol in scored:
            if len(targets) >= MAX_POSITIONS:
                break
            if value > 0 and self.qualifies(symbol):
                targets[symbol] = weight

        # Exits: out of the top ranks, momentum gone, or no longer a
        # qualifier while a stronger candidate waits for the slot.
        for symbol, pos in sorted(positions.items()):
            if symbol in stopped or symbol in targets:
                continue
            value = self.score(symbol)
            weak = value is None or value <= 0 or not self.qualifies(symbol)
            if rank.get(symbol, 99) > HOLD_RANK or weak:
                orders.append(self._sell_all(symbol, pos["qty"]))
                stopped.add(symbol)

        # Entries and top-ups, respecting the cash floor. Cash freed by
        # sells decided this bar only lands next bar, so buys are sized
        # from cash already on hand.
        spendable = max(0.0, cash - CASH_FLOOR * equity)
        for symbol in sorted(targets, key=lambda s: rank[s]):
            if symbol in stopped:
                continue
            target_value = targets[symbol] * equity
            current = position_value(symbol)
            gap = target_value - current
            if current > 0 and gap < -DRIFT_BAND * equity:
                # Trim an overweight winner back to target, banking
                # part of the move instead of letting one memecoin
                # dominate the book.
                pos = positions[symbol]
                trim_qty = int(int(pos["qty"]) * (-gap) / current)
                if trim_qty > 0:
                    orders.append(self._sell_all(symbol, trim_qty))
                continue
            if current > 0 and gap < DRIFT_BAND * equity:
                continue
            notional = min(gap, spendable)
            if notional >= max(self.min_notional, 0.01 * equity):
                orders.append(self._buy(symbol, notional))
                spendable -= notional

        return orders[:16]


def main():
    bot = None
    out = sys.stdout
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        message = json.loads(line)
        kind = message.get("type")
        if kind == "hello":
            bot = Bot(message)
        elif kind == "batch":
            orders = bot.on_batch(message) if bot is not None else []
            reply = {"type": "reply", "seq": message["seq"],
                     "orders": orders}
            out.write(json.dumps(reply, separators=(",", ":")) + "\n")
            out.flush()
        elif kind == "done":
            break


if __name__ == "__main__":
    main()
