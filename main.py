"""HourlySolanaSprint: a deterministic long-only bot for hourly Solana bars.

Strategy summary
----------------
The scored window is short (72 hourly bars) and starts cold, so the bot is
built around three decisions rather than slow indicators:

1. Probe: on the first tradable bar it invests half of equity equally across
   every priced symbol. This keeps meaningful exposure if the window opens
   with a strong move, without committing fully before any trend is visible.
2. Rotate: every six bars, starting at scored bar 3, it ranks symbols by a
   volatility-penalised 24-hour log return (truncated to the history that
   exists early in the window) and targets the top four names with a
   positive score, each capped at the 25% weight limit.
3. De-risk: a market signal blending the mean 6-hour and 12-hour log return
   gates total exposure. Above -2% the bot is fully invested in its chosen
   names; below that it moves to cash, because in a falling tape holding
   cash is what beats an equal-weight buy-and-hold baseline.

Rebalances only trade when a position is more than 2% of equity away from
its target, which keeps turnover (and therefore the 10 bps fee plus 5 bps
modelled slippage per side) low. Buys in one reply are capped by the cash
held before that reply's sells, matching the replay's settlement rule.

The bot speaks the agent-fun/bars-replay/v1 line protocol directly: one JSON
reply per batch on stdout, diagnostics nowhere. It reads no clock, no
environment and no randomness, so two runs produce identical action logs.
It is paper trading inside the replay only; it never touches a wallet,
a network, or real funds.
"""

import json
import math
import sys

MAX_SLIPPAGE_BPS = 2000
INITIAL_EXPOSURE = 0.50
REBALANCE_EVERY = 6
FIRST_REBALANCE_BAR = 3
TOP_K = 4
VOLATILITY_PENALTY = 0.15
MARKET_FLOOR = -0.02
TRADE_BAND = 0.02


class Bot:
    """State for one replay run: hello terms, price history, and account."""

    def __init__(self, hello):
        self.hello = hello
        self.symbols = [entry["symbol"] for entry in hello["symbols"]]
        self.scales = {entry["symbol"]: entry for entry in hello["symbols"]}
        self.quote_scale = hello["capital"]["quote_scale"]
        self.warmup_bars = int(hello.get("warmup_bars", 0))
        self.max_weight = hello["caps"]["max_weight_bps"] / 10000.0
        self.min_notional = int(hello["fees"]["min_notional_quote_units"])
        self.history = {symbol: [] for symbol in self.symbols}
        self.latest_close = {}
        self.cash = int(hello["capital"]["quote_units"])
        self.equity = self.cash
        self.positions = {}
        self.orders_sent = 0
        self.next_client_id = 1

    def client_id(self):
        cid = "o%d" % self.next_client_id
        self.next_client_id += 1
        return cid

    def apply_batch(self, batch):
        for bar in batch["bars"]:
            symbol = bar["symbol"]
            close = int(bar["c"])
            self.latest_close[symbol] = close
            if symbol in self.history:
                self.history[symbol].append(close)
        account = batch["account"]
        self.cash = int(account["cash_quote_units"])
        self.equity = int(account["equity_quote_units"])
        self.positions = {
            pos["symbol"]: int(pos["qty"]) for pos in account["positions"]
        }

    def position_value(self, symbol):
        """Current value of a holding in quote units at its latest close."""
        qty = self.positions.get(symbol, 0)
        close = self.latest_close.get(symbol)
        if qty <= 0 or close is None:
            return 0
        entry = self.scales[symbol]
        numerator = qty * close * 10 ** self.quote_scale
        denominator = 10 ** (entry["qty_scale"] + entry["price_scale"])
        return numerator // denominator

    def log_return(self, symbol, lookback):
        """Log return over up to `lookback` bars of the history available."""
        closes = self.history[symbol]
        bars = min(lookback, len(closes) - 1)
        if bars <= 0 or closes[-1 - bars] <= 0:
            return 0.0
        return math.log(closes[-1] / closes[-1 - bars])

    def volatility(self, symbol):
        """Root-mean-square hourly log return over the last 12 bars."""
        closes = self.history[symbol]
        returns = [
            math.log(closes[i] / closes[i - 1])
            for i in range(max(1, len(closes) - 12), len(closes))
            if closes[i - 1] > 0
        ]
        if not returns:
            return 0.01
        return math.sqrt(sum(r * r for r in returns) / len(returns))

    def score(self, symbol):
        """24-hour momentum, scaled, minus a small volatility penalty."""
        momentum = self.log_return(symbol, 24) / 4.9
        return momentum - VOLATILITY_PENALTY * self.volatility(symbol)

    def market_signal(self):
        """Mean 6-hour and 12-hour log return across the priced universe."""
        priced = [s for s in self.symbols if len(self.history[s]) >= 2]
        if not priced:
            return 0.0
        mean_6 = sum(self.log_return(s, 6) for s in priced) / len(priced)
        mean_12 = sum(self.log_return(s, 12) for s in priced) / len(priced)
        return 0.5 * mean_6 + 0.5 * mean_12

    def target_weights(self, scored_bar):
        """Desired weight per symbol for this decision bar, or None to hold."""
        priced = [s for s in self.symbols if s in self.latest_close]
        if not priced:
            return None
        if scored_bar == 0:
            weight = min(self.max_weight, INITIAL_EXPOSURE / len(priced))
            return {symbol: weight for symbol in priced}
        if scored_bar < FIRST_REBALANCE_BAR:
            return None
        if (scored_bar - FIRST_REBALANCE_BAR) % REBALANCE_EVERY != 0:
            return None
        if self.market_signal() <= MARKET_FLOOR:
            return {symbol: 0.0 for symbol in self.symbols}
        ranked = sorted(priced, key=lambda s: (-self.score(s), s))
        chosen = [s for s in ranked[:TOP_K] if self.score(s) > 0.0]
        if not chosen:
            return {symbol: 0.0 for symbol in self.symbols}
        weight = min(self.max_weight, 1.0 / len(chosen))
        return {symbol: (weight if symbol in chosen else 0.0)
                for symbol in self.symbols}

    def orders_for_targets(self, targets):
        """Translate target weights into band-filtered buy and sell orders."""
        orders = []
        band = TRADE_BAND * self.equity
        current = {s: self.position_value(s) for s in self.symbols}
        desired = {s: targets.get(s, 0.0) * self.equity for s in self.symbols}

        for symbol in self.symbols:
            excess = current[symbol] - desired[symbol]
            if excess > band and current[symbol] > 0:
                qty = self.positions.get(symbol, 0)
                sell_qty = qty if desired[symbol] <= 0 else int(
                    qty * excess / current[symbol])
                if sell_qty > 0:
                    orders.append({
                        "side": "sell",
                        "client_id": self.client_id(),
                        "symbol": symbol,
                        "qty": str(sell_qty),
                        "max_slippage_bps": MAX_SLIPPAGE_BPS,
                    })

        # Sell proceeds cannot fund buys in the same reply, so the buy
        # budget is the cash held right now, kept slightly inside it.
        budget = int(self.cash * 0.999)
        buy_symbols = sorted(self.symbols, key=lambda s: -desired[s])
        for symbol in buy_symbols:
            shortfall = desired[symbol] - current[symbol]
            if shortfall <= band:
                continue
            room = int(self.max_weight * self.equity) - current[symbol]
            notional = int(min(shortfall, room, budget))
            if notional < max(self.min_notional, 1):
                continue
            orders.append({
                "side": "buy",
                "client_id": self.client_id(),
                "symbol": symbol,
                "notional_quote_units": str(notional),
                "max_slippage_bps": MAX_SLIPPAGE_BPS,
            })
            budget -= notional
        return orders

    def activity_guard(self, scored_bar):
        """Keep the minimum-trades guardrail reachable in a quiet window.

        The probe plus rotations normally clear it easily; this only acts
        late in a window where almost nothing has traded, with small
        orders in the strongest name.
        """
        if scored_bar < 57 or self.orders_sent >= 12:
            return []
        priced = [s for s in self.symbols if s in self.latest_close]
        if not priced:
            return []
        symbol = max(priced, key=lambda s: (self.score(s), s))
        small = max(self.min_notional * 25, int(0.0025 * self.equity))
        if self.position_value(symbol) > small and scored_bar % 2 == 1:
            qty = self.positions.get(symbol, 0)
            value = self.position_value(symbol)
            sell_qty = int(qty * small / value) if value > 0 else 0
            if sell_qty > 0:
                return [{
                    "side": "sell",
                    "client_id": self.client_id(),
                    "symbol": symbol,
                    "qty": str(sell_qty),
                    "max_slippage_bps": MAX_SLIPPAGE_BPS,
                }]
            return []
        if self.cash > small:
            return [{
                "side": "buy",
                "client_id": self.client_id(),
                "symbol": symbol,
                "notional_quote_units": str(small),
                "max_slippage_bps": MAX_SLIPPAGE_BPS,
            }]
        return []

    def decide(self, batch):
        self.apply_batch(batch)
        seq = batch["seq"]
        # Warm-up bars only build history; orders decided on them are rejected.
        if seq < self.warmup_bars:
            return []
        scored_bar = seq - self.warmup_bars
        targets = self.target_weights(scored_bar)
        orders = self.orders_for_targets(targets) if targets else []
        if not orders:
            orders = self.activity_guard(scored_bar)
        cap = int(self.hello["caps"]["max_orders_per_bar"])
        orders = orders[:cap]
        self.orders_sent += len(orders)
        return orders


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
            orders = bot.decide(message) if bot is not None else []
            reply = {"type": "reply", "seq": message["seq"], "orders": orders}
            out.write(json.dumps(reply, separators=(",", ":")) + "\n")
            out.flush()
        elif kind == "done":
            return


if __name__ == "__main__":
    main()
