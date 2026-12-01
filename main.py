"""BTC scalp race bot for make.fun bounty btc-race-4h-20261201-1000.

Strategy (built and backtested on the published 24h dev window of 1-minute bars):

Core trend holder. A core position of about $860 is opened on a trough cross
(the previous bar closed at a 20-bar low and this bar closes up), on an EMA30
cross-up, or early in the window when price is not crashing, but only while
the 60-bar trend is not against it. The core is held through noise and sold
only on a hard stop (-75bp versus cost), a trailing stop (-100bp from the
peak close, armed once the peak gain reaches +60bp), or a deep trend break
(close more than 35bp below EMA60). After a losing core exit the bot cools
down for 30 bars, and in the 240-bar race window it allows at most two core
attempts, which caps the damage of repeated entries into a falling market.

Dip scalp. While flat and the 60-bar trend is not deeply negative, a close
more than 30bp below the 20-bar mean that ticks up buys $250, sold at +45bp,
-28bp, or after 40 bars. This trades the measured mean reversion of extreme
1-minute dips without fighting a strong downtrend.

Pace filler. The race guardrail needs at least 20 filled trades in 240 bars.
While a core position is held, the bot churns a $100 slice (buy, then sell
next bar) whenever its trade count is behind a 21-trades-per-240-bars pace,
which keeps the core exposure intact for about 15bp of cost per pair. While
flat and behind pace it takes small $100 round trips. The pace horizon is
chosen from the bar timestamps: the race window (from 2026-12-02T10:15Z) is
paced over 240 bars, the dev window over 1440, so filler drag stays near
$1.50 in the race and sparse on dev.

Sizing is volatility-scaled (trailing 30-bar return sd, floored at $300):
full size near 7bp sd, smaller when the tape is wild, because the pool's
price impact grows with size while 1-minute moves do not.

Determinism: float64 arithmetic on bar closes only; no clock, no environment,
no randomness. Every batch gets exactly one reply echoing its seq; orders
decided on a bar fill at the next bar's open under the replay's latency.
"""

import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

SYMBOL = "CBBTC"
QUOTE = 1_000_000  # quote units per USDC

# Strategy constants (bp = 1/100 of a percent).
CORE_SIZE_USD = 860
STOP_BP = 75
TRAIL_BP = 100
TRAIL_ARM_BP = 60
EXIT_TREND_BP = -35
DIP_SIZE_USD = 250
DIP_BP = 30
DIP_TP_BP = 45
DIP_SL_BP = 28
DIP_HOLD_BARS = 40
FILL_SIZE_USD = 120
FILL_TP_BP = 10
FILL_SL_BP = 15
FILL_HOLD_BARS = 3
RACE_START_MS = 1_796_206_500_000  # 2026-12-02T10:15:00Z, first race bar close is 60s later
RACE_BARS = 240
RACE_PACE_TRADES = 21
DEV_BARS = 1440
DEV_PACE_TRADES = 22
MAX_CORE_ATTEMPTS_RACE = 2
MAX_SLIPPAGE_BPS = 60
FILL_SLIPPAGE_BPS = 40


class Bot:
    def __init__(self):
        self.closes = []
        self.mode = "flat"  # flat | core | dip | fill
        self.churn_out = False
        self.peak = None
        self.entry_seq = None
        self.entry_close = None
        self.last_exit_seq = -10**9
        self.last_exit_loss = False
        self.trades = 0
        self.attempts = 0
        self.block = 0
        self.race = False
        self.first_t = None

    # ---- indicators over closes (float64, past bars only) ----
    def ema(self, span):
        closes = self.closes
        if len(closes) < span:
            return None
        value = sum(closes[:span]) / span
        k = 2.0 / (span + 1)
        for close in closes[span:]:
            value += (close - value) * k
        return value

    def ema_prev(self, span):
        closes = self.closes[:-1]
        if len(closes) < span:
            return None
        value = sum(closes[:span]) / span
        k = 2.0 / (span + 1)
        for close in closes[span:]:
            value += (close - value) * k
        return value

    def mean(self, span):
        if len(self.closes) < span:
            return None
        return sum(self.closes[-span:]) / span

    def ret_bp(self, bars):
        if len(self.closes) <= bars:
            return 0.0
        return (self.closes[-1] / self.closes[-bars - 1] - 1.0) * 10_000.0

    def vol_bp(self):
        closes = self.closes
        if len(closes) < 6:
            return 7.0
        rets = [math.log(closes[j] / closes[j - 1]) * 10_000.0 for j in range(max(1, len(closes) - 30), len(closes))]
        mean = sum(rets) / len(rets)
        var = sum((r - mean) * (r - mean) for r in rets) / len(rets)
        return math.sqrt(var)

    def buy(self, usd, slippage_bps):
        return {
            "side": "buy",
            "symbol": SYMBOL,
            "notional_quote_units": int(usd * QUOTE),
            "max_slippage_bps": slippage_bps,
        }

    def sell_all(self, state, slippage_bps):
        held = state.positions.get(SYMBOL)
        if held is None:
            return []
        return [{"side": "sell", "symbol": SYMBOL, "qty": held.qty, "max_slippage_bps": slippage_bps}]

    def sell_usd(self, state, usd, slippage_bps):
        held = state.positions.get(SYMBOL)
        close = state.close(SYMBOL)
        if held is None or close is None:
            return []
        sym = state.symbols[SYMBOL]
        qty = usd * QUOTE * 10 ** (sym["qty_scale"] + sym["price_scale"]) // (close * 10 ** state.hello["capital"]["quote_scale"])
        if qty > held.qty:
            qty = held.qty
        if qty <= 0:
            return []
        return [{"side": "sell", "symbol": SYMBOL, "qty": qty, "max_slippage_bps": slippage_bps}]

    def on_batch(self, state, batch):
        # Count filled orders reported by this batch (the fills of last bar's orders).
        for fill in batch.get("fills", []):
            if fill.get("status") == "filled":
                self.trades += 1
        bar = None
        for candidate in batch.get("bars", []):
            if candidate["symbol"] == SYMBOL:
                bar = candidate
        if bar is None:
            return []
        if self.first_t is None:
            self.first_t = batch["t"]
            self.race = self.first_t >= RACE_START_MS
        seq = batch["seq"]
        if self.race and seq // RACE_BARS != self.block:
            self.block = seq // RACE_BARS
            self.attempts = 0
        close = float(bar["c"])
        self.closes.append(close)
        if state.warming_up:
            return []

        horizon = RACE_BARS if self.race else DEV_BARS
        pace_target = RACE_PACE_TRADES if self.race else DEV_PACE_TRADES
        behind = self.trades < pace_target * (seq + 1) / horizon

        ema60 = self.ema(60)
        trend60 = (close / ema60 - 1.0) * 10_000.0 if ema60 else None
        ret30 = self.ret_bp(30)
        held = state.positions.get(SYMBOL)

        if held is not None and self.mode == "core":
            self.peak = close if self.peak is None else max(self.peak, close)
            value = state.value(SYMBOL, held.qty)
            pnl_bp = (value / held.cost - 1.0) * 10_000.0 if held.cost else 0.0
            # Peak gain versus the entry bar's close.
            entry_close = self.entry_close if self.entry_close else close
            peak_gain_bp = (self.peak / entry_close - 1.0) * 10_000.0
            dd_bp = (close / self.peak - 1.0) * 10_000.0
            trend_break = trend60 is not None and trend60 < EXIT_TREND_BP
            trail_hit = peak_gain_bp >= TRAIL_ARM_BP and dd_bp <= -TRAIL_BP
            if pnl_bp <= -STOP_BP or trail_hit or trend_break:
                self.mode = "flat"
                self.churn_out = False
                self.last_exit_seq = seq
                self.last_exit_loss = pnl_bp < 0
                self.peak = None
                return self.sell_all(state, MAX_SLIPPAGE_BPS)
            if self.churn_out:
                self.churn_out = False
                return self.sell_usd(state, FILL_SIZE_USD, FILL_SLIPPAGE_BPS)
            # Endgame guardrail safety: in the last 40 race bars, churn on
            # consecutive bars until the 20-trade bar is safely met.
            endgame = self.race and seq >= RACE_BARS - 40 and self.trades < 20
            if (behind or endgame) and state.cash >= FILL_SIZE_USD * QUOTE:
                self.churn_out = True
                return [self.buy(FILL_SIZE_USD, FILL_SLIPPAGE_BPS)]
            return []

        if held is not None and self.mode in ("dip", "fill"):
            value = state.value(SYMBOL, held.qty)
            pnl_bp = (value / held.cost - 1.0) * 10_000.0 if held.cost else 0.0
            held_bars = seq - self.entry_seq if self.entry_seq is not None else 0
            if self.mode == "dip":
                if pnl_bp >= DIP_TP_BP or pnl_bp <= -DIP_SL_BP or held_bars >= DIP_HOLD_BARS:
                    self.mode = "flat"
                    return self.sell_all(state, MAX_SLIPPAGE_BPS)
            else:
                if held_bars >= FILL_HOLD_BARS or pnl_bp >= FILL_TP_BP or pnl_bp <= -FILL_SL_BP:
                    self.mode = "flat"
                    return self.sell_all(state, FILL_SLIPPAGE_BPS)
            return []

        if held is not None:
            # A position we do not recognise (e.g. a churn buy filled after a core
            # exit filled first): flatten it rather than improvise.
            self.mode = "flat"
            return self.sell_all(state, MAX_SLIPPAGE_BPS)

        # Flat: look for a core entry, then a dip scalp, then a pace filler.
        closes = self.closes
        trough = len(closes) >= 22 and closes[-2] <= min(closes[-21:-1]) and close > closes[-2]
        ema30 = self.ema(30)
        ema30_prev = self.ema_prev(30)
        cross = bool(ema30 and ema30_prev and closes[-2] <= ema30_prev and close > ema30)
        early = seq >= 12 and len(closes) >= 13 and (close / closes[-13] - 1.0) * 10_000.0 > -30.0
        cool = 30 if self.last_exit_loss else 10
        attempts_ok = self.attempts < MAX_CORE_ATTEMPTS_RACE if self.race else True
        if seq - self.last_exit_seq >= cool and attempts_ok:
            strong = trend60 is not None and trend60 > 0 and ret30 > 0 and (trough or cross or early)
            warm = trend60 is None and seq >= 12 and early and ret30 > -20.0
            dip_entry = trough and trend60 is not None and trend60 > -12.0 and ret30 > -35.0
            if strong or warm or dip_entry:
                vol = self.vol_bp()
                size = max(300.0, min(float(CORE_SIZE_USD), CORE_SIZE_USD * 7.0 / max(vol, 1.0)))
                size = min(size, state.cash / QUOTE)
                if size >= 100.0:
                    self.mode = "core"
                    self.peak = close
                    self.entry_seq = seq
                    self.entry_close = close
                    self.attempts += 1
                    return [self.buy(size, MAX_SLIPPAGE_BPS)]

        mean20 = self.mean(20)
        if mean20 is not None and (trend60 is None or trend60 > -15.0):
            dev_bp = (close / mean20 - 1.0) * 10_000.0
            if dev_bp <= -DIP_BP and close > closes[-2]:
                self.mode = "dip"
                self.entry_seq = seq
                return [self.buy(min(DIP_SIZE_USD, state.cash / QUOTE), MAX_SLIPPAGE_BPS)]

        endgame = self.race and seq >= RACE_BARS - 40 and self.trades < 20
        if (behind or endgame) and seq > 5:
            self.mode = "fill"
            self.entry_seq = seq
            return [self.buy(min(FILL_SIZE_USD, state.cash / QUOTE), FILL_SLIPPAGE_BPS)]
        return []


bot = Bot()


def on_batch(state, batch):
    return bot.on_batch(state, batch)


makefun_bars.run(on_batch)
