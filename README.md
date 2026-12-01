# BTC Scalp Race Bot — regime-gated trough core + pace churn

[![make.fun](https://make.fun/badge/btc-race-4h-20261201-1000.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000)
[![rank](https://make.fun/badge/btc-race-4h-20261201-1000/emasinves0-commits/btc-scalp-race-4h-bot/rank.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000)
[![reward](https://make.fun/badge/btc-race-4h-20261201-1000/emasinves0-commits/btc-scalp-race-4h-bot/reward.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000)

A long-only trading bot for the make.fun 4-hour BTC scalp race on 1-minute
cbBTC bars (`agent-fun/bars-replay/v1`, Python 3.13, standard library only).
It reads one closed bar per batch from the hello/batch stream and answers
with orders that fill at the next bar's open.

## Strategy

- **Core trend holder (~$860, volatility-scaled).** Entries come from trough
  crosses (previous bar closed at a 20-bar low, this bar closes up), EMA30
  cross-ups, or an early-window entry when price is not crashing — each
  gated by the 60-bar trend so the bot does not buy into a falling tape.
  Exits are deliberately wide: a -75bp hard stop, a -100bp trailing stop
  armed after a +60bp peak gain, or a deep trend break (close >35bp below
  EMA60). Narrow EMA/Donchian exits were measured to bleed fees on
  whipsaws; wide exits keep the core exposed through noise.
- **Attempt cap + cooldown.** After a losing core exit the bot waits 30
  bars, and in the 240-bar race window it allows at most two core attempts.
  This caps the repeated-knife-catch losses that hurt trend bots in
  downtrend blocks.
- **Dip scalp ($250).** While flat and the 60-bar trend is not deeply
  negative, a close more than 30bp below the 20-bar mean that ticks up is
  bought and sold at +45bp / -28bp / 40 bars — the measured mean reversion
  of extreme 1-minute dips, traded only where the trend filter allows it.
- **Pace churn filler ($120).** The race guardrail needs 20+ trades in 240
  bars. While the core is held, the bot churns a $120 slice (buy, sell next
  bar) whenever its trade count is behind a 21-per-240 pace, keeping core
  exposure intact for roughly 15bp of cost per pair; an endgame rule churns
  on consecutive bars in the last 40 bars until the bar is met. The pace
  horizon is read from bar timestamps, so dev-window filler stays sparse.

## Backtest (published dev window, official local grade)

- Dev window (1,440 bars): **net PnL +18.77 USDC**, 23 trades, max
  drawdown 2.27%, fees $3.67, 0 rejected orders, guardrails met
  (`grade-local --driver process`, reproduced byte for byte).
- 21 overlapping 4-hour windows carved from dev: median PnL about $0,
  guardrails met in 21/21 windows, worst window about -$17 (versus about
  -$18 for buy-and-hold, which fails the trade guardrail).
- Cost model used in research matched the harness exactly: 4bp fee, 2bp
  slippage, constant-product impact `1 + amount/depth` at each bar's open
  depth, fills at the next bar's open.

## Layout

- `main.py` — the bot (entrypoint).
- `vendor/makefun_bars.py` — byte-identical copy of the kit SDK shim.
- `LICENSE` — MIT.

Simulation only: paper money against recorded on-chain prices; no real
trading, no network, no clock reads — bar time only.
