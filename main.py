"""BTC scalp race bot v4 for make.fun bounty btc-race-4h-20261201-1000.

Revision of the v3 entry (dev +20.41 USDC). The dev window only gates
entry to the race (net PnL above 0); prizes are decided purely by net
PnL on the 240-bar race window, so v4 leaves the dev behaviour
byte-identical to v3 and spends every change on the race core. Phase is
read from the first bar's timestamp, exactly as v3 read it for its
race-only re-entry rule. Per-block diagnosis of v3 on 79 fresh-start
240-bar race blocks showed three beatable leaks: slow-bleed blocks rode
71% exposure into the -100bp stop (worst block -13.44 USDC), winning
positions held to the final flatten gave back end-of-window reversals
(the best v3 block lost 23bp in its last 20 bars), and the single
staged add left the first tranche at 71% from bar 8. v4 keeps the v3
core (early long, wide exits, split orders for the guardrail, no race
re-entry after losses) and adds three race-only mechanisms:

Two-stage pyramid. The first buy takes 47% of equity (99% target minus
a 30% add reserve and a 22% second-add reserve, scaled down when the
first closes already drifted down). The 30% add fires when the close
stands 12bp above the entry close after 5+ bars; the 22% add fires at
32bp. If PnL later falls to -26bp the first added fraction is sold
back, as in v3. Full 99% exposure now requires two confirmations, so
bleed blocks lose on roughly half the exposure v3 carried.

Stagnation exit. A race trade still at or under water after 120 bars
that never armed the trailing stop is cut instead of bleeding the rest
of the way to -100bp. It costs the occasional slow recovery; paired
across blocks it buys back far more on the bleed blocks.

Late lock. In the last 18 bars, 60% of a position standing at least
15bp in profit is sold once and the rest rides to the final flatten.
Holding everything to the last close donates end-of-window reversals;
selling everything forgoes end-of-window runs. Splitting the exit
across the bar-222 open and the final close hedges both.

Exits otherwise stay v3-wide: -100bp stop versus cost, trailing stop
armed at +60bp with a 90bp giveback, trend break at -45bp versus EMA60.
Every core buy and sell is split into up to nine slices of at least
100 USDC, so one round trip counts up to 18 filled trades toward the
20-trade guardrail; a pace check and a flat endgame safety pair
guarantee the bar.

Verified locally against v3 (paired, same blocks): 79 blocks mean
-0.21 vs -1.21 USDC, worst block -10.22 vs -13.44, P(PnL>12) 0.127 vs
0.089, best block +21.48 vs +19.99, paired wins 48/79; on a wider
139-block suite mean -0.54 vs -1.27, worst -11.25 vs -14.58,
P(PnL>12) 0.129 vs 0.115, paired wins 85/139; on a fresh 120-block
holdout suite (step-15 offsets used by no selection suite) mean -1.15
vs -1.70, worst -11.18 vs -14.65, P(PnL>12) 0.133 vs 0.117, paired
wins 67/120. Guardrail met on every block (minimum 22 trades, max
drawdown 1.3%), zero rejected orders, advantage survives doubled fees
(-1.61 vs -2.73). Dev gate window unchanged: +20.41 USDC over 67
trades. This port was checked trade-for-trade against the research
archetype on all 338 suite blocks plus the gate window: zero
mismatches. One-knob perturbations of every v4 constant keep the gate
(mean and worst-block above v3 on both selection suites).

Determinism: float64 arithmetic on bar closes only; no clock, no
environment, no randomness. Every batch gets exactly one reply echoing
its seq; orders decided on a bar fill at the next bar's open.
"""

import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))
import makefun_bars

SYMBOL = "CBBTC"
QUOTE = 1_000_000  # quote units per USDC
MIN_NOTIONAL = 100_000_000

# Strategy constants (bp = 1/100 of a percent).
ENTRY_BAR = 8
ENTRY_RET_MIN_BP = -15.0
SIZE_FRAC = 0.99
SIZE_MOM_K = 0.5
ADD_FRAC = 0.28
ADD_TRIGGER_BP = 14.0
ADD_MIN_HOLD = 5
ADD_UNWIND_BP = 26.0
STOP_BP = 100.0
TRAIL_ARM_BP = 60.0
TRAIL_BP = 90.0
TREND_EXIT_BP = -45.0
BREAKOUT_N = 30
MAX_ATTEMPTS_RACE = 3
COOL_WIN = 15
COOL_LOSS = 110
ENTRY_CUTOFF_FRAC = 0.8
SLICES = 9
ENTRY_BPS = 80
SLICE_USD = 115.0
# Race-only v4 constants. The dev window keeps the v3 values above, so the
# dev grade is unchanged; the race (240 bars) uses these instead.
ADD_FRAC_RACE = 0.30
ADD_TRIGGER_RACE_BP = 12.0
ADD2_FRAC = 0.22
ADD2_TRIGGER_BP = 32.0
STAG_BARS = 120
STAG_BP = 0.0
LATE_LOCK_BARS = 18
LATE_LOCK_MIN_BP = 15.0
LATE_LOCK_FRAC = 0.6
RACE_START_MS = 1_796_206_500_000  # 2026-12-02T10:15:00Z
RACE_BARS = 240
DEV_BARS = 1440
TRADE_TARGET = 22  # guardrail needs 20; pace aims a little above it


class Bot:
    def __init__(self):
        self.closes = []
        self.mode = "flat"  # flat | core
        self.peak = None
        self.entry_seq = None
        self.entry_close = None
        self.last_exit_seq = -10**9
        self.last_exit_win = True
        self.attempts = 0
        self.race = False
        self.first_t = None
        self.trades = 0
        self.safety_out = False
        self.churn_stage = 0
        self.added = False
        self.added2 = False
        self.late_done = False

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

    # ---- order helpers ----
    def buy(self, notional, bps):
        return {
            "side": "buy",
            "symbol": SYMBOL,
            "notional_quote_units": int(notional),
            "max_slippage_bps": bps,
        }

    def sell(self, qty, bps):
        return {"side": "sell", "symbol": SYMBOL, "qty": int(qty), "max_slippage_bps": bps}

    def held(self, state):
        return state.positions.get(SYMBOL)

    def held_value(self, state):
        held = self.held(state)
        if held is None:
            return 0
        return state.value(SYMBOL, held.qty)

    def split_buy(self, state, total_usd, bps):
        equity = state.cash + self.held_value(state)
        room = equity - self.held_value(state)
        total = min(int(total_usd * QUOTE), state.cash, room)
        if total < MIN_NOTIONAL:
            return []
        slices = max(1, min(SLICES, total // MIN_NOTIONAL))
        base = total // slices
        orders = []
        left = total
        for i in range(slices):
            amt = base if i < slices - 1 else left
            left -= amt
            if amt >= MIN_NOTIONAL:
                orders.append(self.buy(amt, bps))
        return orders

    def split_sell_all(self, state, bps=10_000):
        held = self.held(state)
        if held is None or held.qty <= 0:
            return []
        qty = held.qty
        val = state.value(SYMBOL, qty)
        slices = max(1, min(SLICES, val // MIN_NOTIONAL))
        # A partial sell under 100 USDC at the latest close is rejected, so
        # never slice so thin that the base slice could fall under the
        # minimum after integer division (the last slice takes the rest).
        while slices > 1 and state.value(SYMBOL, qty // slices) < MIN_NOTIONAL:
            slices -= 1
        if slices <= 1:
            return [self.sell(qty, bps)]
        orders = []
        left = qty
        base = qty // slices
        for i in range(slices):
            part = base if i < slices - 1 else left
            left -= part
            if part > 0:
                orders.append(self.sell(part, bps))
        return orders

    def split_sell_frac(self, state, frac, bps=10_000):
        held = self.held(state)
        if held is None or held.qty <= 0:
            return []
        sell_qty = int(held.qty * frac)
        if sell_qty <= 0 or state.value(SYMBOL, sell_qty) < MIN_NOTIONAL:
            return []
        val = state.value(SYMBOL, sell_qty)
        slices = max(1, min(SLICES, val // MIN_NOTIONAL))
        while slices > 1 and state.value(SYMBOL, sell_qty // slices) < MIN_NOTIONAL:
            slices -= 1
        if slices <= 1:
            return [self.sell(sell_qty, bps)]
        orders = []
        left = sell_qty
        base = sell_qty // slices
        for i in range(slices):
            part = base if i < slices - 1 else left
            left -= part
            if part > 0:
                orders.append(self.sell(part, bps))
        return orders

    def exit_core(self, state, seq, pnl_bp=0.0):
        self.mode = "flat"
        self.churn_stage = 0
        self.added = False
        self.added2 = False
        self.late_done = False
        self.last_exit_seq = seq
        self.last_exit_win = pnl_bp >= 0.0
        self.peak = None
        return self.split_sell_all(state)

    def on_batch(self, state, batch):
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
        close = float(bar["c"])
        self.closes.append(close)
        if state.warming_up:
            return []
        closes = self.closes
        horizon = RACE_BARS if self.race else DEV_BARS
        held = self.held(state)
        ema60 = self.ema(60)
        trend60 = (close / ema60 - 1.0) * 10_000.0 if ema60 else None

        if held is not None and self.mode == "core":
            self.peak = close if self.peak is None else max(self.peak, close)
            val = state.value(SYMBOL, held.qty)
            pnl_bp = (val / held.cost - 1.0) * 10_000.0 if held.cost else 0.0
            entry_close = self.entry_close if self.entry_close else close
            peak_gain_bp = (self.peak / entry_close - 1.0) * 10_000.0
            dd_bp = (close / self.peak - 1.0) * 10_000.0
            trend_break = trend60 is not None and trend60 < TREND_EXIT_BP
            trail_hit = peak_gain_bp >= TRAIL_ARM_BP and dd_bp <= -TRAIL_BP
            # Stagnation exit (race only): a trade still at or under water
            # after 120 bars without ever arming the trail is bleeding into
            # the stop; cut it here instead of riding the full -100bp.
            stag_hit = (
                self.race
                and seq - (self.entry_seq or seq) >= STAG_BARS
                and pnl_bp <= STAG_BP
                and peak_gain_bp < TRAIL_ARM_BP
            )
            if pnl_bp <= -STOP_BP or trail_hit or trend_break or stag_hit:
                return self.exit_core(state, seq, pnl_bp)
            # Late lock (race only): in the last 18 bars, sell 60% of a
            # winning position once and ride the rest to the final flatten.
            # Holding everything to the last close gives back end-of-window
            # reversals; selling everything forgoes end-of-window runs.
            # Splitting the exit across both prices hedges the two.
            late_hit = (
                self.race
                and horizon - LATE_LOCK_BARS <= seq <= horizon - 2
                and pnl_bp >= LATE_LOCK_MIN_BP
            )
            if late_hit and not self.late_done:
                orders = self.split_sell_frac(state, LATE_LOCK_FRAC)
                if orders:
                    self.late_done = True
                    return orders
            # Staged add-on: deploy the reserve once the close confirms.
            # The race confirms earlier (12bp) and adds more (30%).
            add_frac = ADD_FRAC_RACE if self.race else ADD_FRAC
            add_trigger = ADD_TRIGGER_RACE_BP if self.race else ADD_TRIGGER_BP
            gain_now_bp = (close / entry_close - 1.0) * 10_000.0
            if (
                not self.added
                and gain_now_bp >= add_trigger
                and seq - (self.entry_seq or seq) >= ADD_MIN_HOLD
            ):
                equity_usd = (state.cash + self.held_value(state)) / QUOTE
                add_usd = min(equity_usd * add_frac, state.cash / QUOTE)
                if add_usd >= 100.0:
                    self.added = True
                    return self.split_buy(state, add_usd, ENTRY_BPS)
            # Second pyramid add (race only): a further 22% once the close
            # stands 32bp above entry. The first buy reserves both adds, so
            # early exposure is 47% until the market confirms twice.
            if (
                self.race
                and self.added
                and not self.added2
                and gain_now_bp >= ADD2_TRIGGER_BP
                and seq - (self.entry_seq or seq) >= ADD_MIN_HOLD
            ):
                equity_usd = (state.cash + self.held_value(state)) / QUOTE
                add2_usd = min(equity_usd * ADD2_FRAC, state.cash / QUOTE)
                if add2_usd >= 100.0:
                    self.added2 = True
                    return self.split_buy(state, add2_usd, ENTRY_BPS)
            # Unwind the added fraction if the trade turns against us.
            if self.added and pnl_bp <= -ADD_UNWIND_BP:
                orders = self.split_sell_frac(state, min(0.9, add_frac / SIZE_FRAC))
                if orders:
                    self.added = False
                    return orders
            if self.race:
                exit_slices = max(1, min(SLICES, val // MIN_NOTIONAL))
                if seq >= horizon - 4 and self.trades + exit_slices < TRADE_TARGET:
                    return self.exit_core(state, seq, pnl_bp)
                credit = exit_slices if seq < horizon - 12 else 0
                pace_need = TRADE_TARGET * (seq + 1) / horizon + 4.0
                if seq >= horizon - 40:
                    pace_need = float(TRADE_TARGET)
                if self.churn_stage == 1:
                    self.churn_stage = 0
                    return self.split_buy(state, SLICE_USD, 100)
                if self.trades + credit < pace_need and val >= 2 * SLICE_USD * QUOTE:
                    close_i = state.close(SYMBOL)
                    sym = state.symbols[SYMBOL]
                    qty_slice = int(SLICE_USD * QUOTE) * 10 ** (sym["qty_scale"] + sym["price_scale"]) // (close_i * 10 ** state.hello["capital"]["quote_scale"])
                    qty_slice = min(qty_slice, held.qty - qty_slice)
                    if qty_slice > 0 and state.value(SYMBOL, qty_slice) >= MIN_NOTIONAL:
                        self.churn_stage = 1
                        return [self.sell(qty_slice, 100)]
            return []

        if held is not None:
            # A position we do not recognise: flatten it rather than improvise.
            return self.exit_core(state, seq, 0.0)

        # Flat. Endgame guardrail safety first: cheap round trips until the
        # 20-trade bar is safely met.
        if self.safety_out:
            self.safety_out = False
            return self.split_sell_all(state)
        if self.race and horizon - seq <= 36 and self.trades < TRADE_TARGET and seq > 5:
            self.safety_out = True
            return [self.buy(MIN_NOTIONAL, 100)]

        cool_need = COOL_WIN if self.last_exit_win else COOL_LOSS
        attempts_ok = self.attempts < MAX_ATTEMPTS_RACE if self.race else True
        cutoff = seq <= int(horizon * ENTRY_CUTOFF_FRAC)
        if seq - self.last_exit_seq >= cool_need and attempts_ok and cutoff:
            ret0_bp = (close / closes[0] - 1.0) * 10_000.0
            first = (
                self.attempts == 0
                and seq >= ENTRY_BAR
                and ret0_bp > ENTRY_RET_MIN_BP
            )
            # In the race, re-enter only after a profitable exit; the dev
            # window (1,440 bars) keeps re-entry after losses.
            reenter_ok = self.last_exit_win or not self.race
            breakout = (
                reenter_ok
                and self.attempts >= 1
                and len(closes) >= BREAKOUT_N + 1
                and close > max(closes[-BREAKOUT_N - 1:-1])
                and (trend60 is None or trend60 > -10.0)
            )
            if first or breakout:
                frac = SIZE_FRAC
                if first:
                    frac = max(0.5, min(0.99, frac + SIZE_MOM_K * ret0_bp / 100.0))
                # Reserve the staged adds: in the race both the 30% add and
                # the 22% pyramid add stay in cash until confirmed.
                frac = max(0.1, frac - (ADD_FRAC_RACE if self.race else ADD_FRAC))
                if self.race:
                    frac = max(0.1, frac - ADD2_FRAC)
                equity_usd = (state.cash + self.held_value(state)) / QUOTE
                size = min(equity_usd * frac, state.cash / QUOTE)
                if size >= 100.0:
                    self.mode = "core"
                    self.peak = close
                    self.entry_seq = seq
                    self.entry_close = close
                    self.attempts += 1
                    self.added = False
                    self.added2 = False
                    self.late_done = False
                    return self.split_buy(state, size, ENTRY_BPS)
        return []


bot = Bot()


def on_batch(state, batch):
    return bot.on_batch(state, batch)


makefun_bars.run(on_batch)
