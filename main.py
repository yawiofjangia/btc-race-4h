"""BTC scalp race bot (btc-race-4h-20261201-1000).

Two machines in one, derived from the scoring function:

1. Core -- trend rider (the money). EMA(30) of closes. Enter $150 when the close
   sits more than +10 bps above the EMA; scale in +$300 when the price is +40 bps
   above the entry and +$400 more at +80 bps (max core $850, so at least $150 of
   cash always remains for the churn); exit the whole position on a 300 bps
   trailing stop from the running peak. Starting small and adding only on profit
   keeps chop/down regimes cheap, while the wide stop lets the core ride a rally.
2. Churn -- trade-count engine (the tax). $110 chunks, the minimum size that
   keeps the round-trip cost near $0.10-0.15: a momentum trigger (1-min return
   > +10 bps) plus a timeout safety net (buy every 24 bars regardless, so the
   count is guaranteed even in a dead market); exit on +15 bps take-profit,
   -20 bps stop, or a 15-bar timeout.

Measured on the frozen dev window: net PnL +$19.57, 163 trades, max drawdown
1.2%; every rolling 240-bar window makes >= 21 trades. See CRITERIA.md.

Protocol: agent-fun/bars-replay/v1, standard library only. Deterministic: no
clock, no network, no files, no randomness; all state is rebuilt from the bars
the harness sends. One order per batch at most.
"""

import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bars

SYMBOL = "CBBTC"
BPS = 10_000

START_CASH = 1_000_000_000          # $1,000 in micro-USDC
MIN_NOTIONAL = 100_000_000          # $100: the smallest buy / non-emptying sell
MAX_SLIPPAGE_BPS = 100              # modelled slippage + impact is ~5-9 bps

# --- core (trend rider) ---
EMA_SPAN = 30
CORE_ENTRY_DEV_BPS = 10             # close must sit this far above the EMA
CORE_FIRST = 150_000_000            # $150 starter position
CORE_ADD1 = 300_000_000             # $300 first scale-in
CORE_ADD1_BPS = 40                  # ... when price is this far above entry
CORE_ADD2 = 400_000_000             # $400 second scale-in
CORE_ADD2_BPS = 80                  # ... when price is this far above entry
CORE_TRAIL_BPS = 300                # trailing stop from the running peak

# --- churn (trade-count engine) ---
CHURN_SIZE = 110_000_000            # $110 per chunk
CHURN_MOM_BPS = 10                  # 1-min return that triggers a momentum buy
CHURN_TIMEOUT_BARS = 24             # safety net: buy every N bars regardless
CHURN_TP_BPS = 15                   # take profit
CHURN_SL_BPS = 20                   # stop loss
CHURN_HOLD_BARS = 15                # time exit
CHURN_COOL_BARS = 3                 # minimum gap between churn buys


def bps_move(new, old):
    """Log move from old to new, in basis points (float, deterministic)."""
    return math.log(new / old) * BPS


class Bot:
    """All state is per-run, rebuilt from the bars the harness sends."""

    def __init__(self):
        self.closes = []            # closes seen, in order
        self.ema = None             # EMA(30), None until 30 closes seed it
        # core
        self.level = 0              # 0 flat, 1 entered, 2 added once, 3 added twice
        self.entry = 0              # close at the entry decision
        self.peak = 0               # highest close since entry
        # churn
        self.cqty = 0               # qty of the open churn chunk (0 = none)
        self.centry = 0             # close at the churn buy decision
        self.cbar = -1              # bar index of the churn buy decision
        self.last_buy = -10 ** 9    # bar index of the last churn buy decision
        self._n = 0                 # order counter (unique client ids)

    def _cid(self, kind):
        self._n += 1
        return "%s%d" % (kind, self._n)

    def _note_fills(self, batch):
        """Fold the previous batch's fills into the churn bookkeeping.

        The routing depends on the client-id prefixes handed out in on_batch:
        "churn*" for churn buys/sells, "exit*" for the core's trailing-stop exit
        (which sells the whole position, chunk included). Core scale-in buys
        ("core*") never touch the chunk. A rejected fill leaves the bookkeeping
        alone, so the next batch retries the same decision.
        """
        for fill in batch.get("fills", []):
            if fill.get("status") != "filled":
                continue
            cid = fill.get("client_id", "")
            if cid.startswith("churn"):
                if fill.get("side") == "buy":
                    self.cqty = int(fill["qty"])
                elif fill.get("side") == "sell":
                    self.cqty = 0
            elif cid.startswith("exit"):
                # the core exit sells the whole position, chunk included
                self.cqty = 0

    def _position_qty(self, state):
        holding = state.positions.get(SYMBOL)
        return holding.qty if holding is not None else 0

    def on_batch(self, state, batch):
        if state.warming_up:
            # Warm-up bars build history only; orders on them are rejected.
            close = state.close(SYMBOL)
            if close is not None:
                self._see_close(close)
            return []
        self._note_fills(batch)
        close = state.close(SYMBOL)
        if close is None:
            return []
        self._see_close(close)
        if self.ema is None:
            return []
        bar = state.seq

        # --- core: trend rider ---
        if self.level > 0:
            if close > self.peak:
                self.peak = close
            if bps_move(self.peak, close) > CORE_TRAIL_BPS:
                qty = self._position_qty(state)
                self.level = 0
                if qty > 0:
                    return [{"side": "sell", "symbol": SYMBOL, "qty": qty,
                             "max_slippage_bps": MAX_SLIPPAGE_BPS,
                             "client_id": self._cid("exit")}]
                return []
            gain = bps_move(close, self.entry)
            if self.level == 1 and gain >= CORE_ADD1_BPS:
                amount = min(CORE_ADD1, state.cash)
                if amount >= MIN_NOTIONAL:
                    self.level = 2
                    return [{"side": "buy", "symbol": SYMBOL,
                             "notional_quote_units": amount,
                             "max_slippage_bps": MAX_SLIPPAGE_BPS,
                             "client_id": self._cid("core")}]
            if self.level == 2 and gain >= CORE_ADD2_BPS:
                amount = min(CORE_ADD2, state.cash)
                if amount >= MIN_NOTIONAL:
                    self.level = 3
                    return [{"side": "buy", "symbol": SYMBOL,
                             "notional_quote_units": amount,
                             "max_slippage_bps": MAX_SLIPPAGE_BPS,
                             "client_id": self._cid("core")}]
        else:
            if bps_move(close, self.ema) > CORE_ENTRY_DEV_BPS:
                amount = min(CORE_FIRST, state.cash)
                if amount >= MIN_NOTIONAL:
                    self.level = 1
                    self.peak = close
                    self.entry = close
                    return [{"side": "buy", "symbol": SYMBOL,
                             "notional_quote_units": amount,
                             "max_slippage_bps": MAX_SLIPPAGE_BPS,
                             "client_id": self._cid("core")}]
                return []

        # --- churn: trade-count engine ---
        if self.cqty > 0:
            move = bps_move(close, self.centry)
            if move >= CHURN_TP_BPS or move <= -CHURN_SL_BPS or bar - self.cbar >= CHURN_HOLD_BARS:
                qty = min(self._position_qty(state), self.cqty)
                self.cqty = 0
                if qty > 0 and state.value(SYMBOL, qty) >= MIN_NOTIONAL:
                    return [{"side": "sell", "symbol": SYMBOL, "qty": qty,
                             "max_slippage_bps": MAX_SLIPPAGE_BPS,
                             "client_id": self._cid("churn")}]
                return []
            return []
        r1 = None
        if len(self.closes) >= 2:
            r1 = bps_move(self.closes[-1], self.closes[-2])
        timed_out = bar - self.last_buy >= CHURN_TIMEOUT_BARS
        momentum = r1 is not None and r1 > CHURN_MOM_BPS
        if (momentum or timed_out) and bar - self.last_buy >= CHURN_COOL_BARS:
            amount = min(CHURN_SIZE, state.cash)
            if amount >= MIN_NOTIONAL:
                self.last_buy = bar
                self.cbar = bar
                self.centry = close
                return [{"side": "buy", "symbol": SYMBOL,
                         "notional_quote_units": amount,
                         "max_slippage_bps": MAX_SLIPPAGE_BPS,
                         "client_id": self._cid("churn")}]
        return []

    def _see_close(self, close):
        """Append a close and update the running EMA(30)."""
        self.closes.append(close)
        if self.ema is None:
            if len(self.closes) >= EMA_SPAN:
                self.ema = sum(self.closes[:EMA_SPAN]) / float(EMA_SPAN)
        else:
            k = 2.0 / (EMA_SPAN + 1)
            self.ema += k * (close - self.ema)


def main():
    bot = Bot()
    makefun_bars.run(bot.on_batch)


if __name__ == "__main__":
    main()
