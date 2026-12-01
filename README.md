# BTC Scalp Race Bot v2 — early full long, wide exits, split-order guardrail

[![make.fun](https://make.fun/badge/btc-race-4h-20261201-1000.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000)
[![rank](https://make.fun/badge/btc-race-4h-20261201-1000/emasinves0-commits/btc-scalp-race-4h-bot/rank.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000)
[![reward](https://make.fun/badge/btc-race-4h-20261201-1000/emasinves0-commits/btc-scalp-race-4h-bot/reward.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000)

A long-only trading bot for the make.fun 4-hour BTC scalp race on 1-minute
cbBTC bars (`agent-fun/bars-replay/v1`, Python 3.13, standard library only).
It reads one closed bar per batch from the hello/batch stream and answers
with orders that fill at the next bar's open. This is a revision of the v1
entry (dev +18.77 USDC): v2 replaces the cross-waiting core and its churn
drag with an early full long, wider exits, breakout re-entry after a long
cooldown, and split orders that satisfy the trade guardrail directly.

## Strategy

- **Early full long (90% of equity).** Ten bars into the window, if price
  is no more than 15bp below the first close, the bot buys. In a 240-bar
  race, waiting for a trough or EMA cross enters up-moves late; the 15bp
  filter still refuses a window that is already falling.
- **Wide exits.** The core sells only on a -100bp stop versus cost, a
  -100bp trailing stop from the peak close armed at +60bp, or a deep trend
  break (close more than 50bp below EMA60). A full round trip costs about
  26bp in fees, slippage and impact, so exits are kept wide enough that
  1-minute noise does not trigger fee-paying round trips.
- **Breakout re-entry, long cooldown.** After an exit the bot waits 80
  bars, then may re-enter (at most 3 core attempts in the race window,
  entries only in the first 80% of the window) on a close above the
  highest close of the prior 30 bars with the 60-bar trend not deeply
  negative. The long cooldown is the main downside protection: it stops
  repeated entries into a falling tape.
- **Split orders for the guardrail.** Every core buy and sell is split
  into up to nine slices of at least 100 USDC, so one round trip counts up
  to 18 filled trades toward the 20-trade bar. Splitting never pays less
  than sending whole — later slices trade against a pool the earlier ones
  moved — so this spends a fraction of a bp of extra impact to remove the
  pace-churn drag v1 paid on every block. A pace check sells and rebuys
  one 115 USDC slice only when the remaining exit slices cannot cover the
  trade target, and a flat endgame safety pair guarantees the bar in the
  last 36 bars.

## Backtest

Research used a local replay reimplemented from the rules (4bp fee, 2bp
slippage, constant-product impact at each bar's open depth, fills at the
next bar's open); it reproduced v1's official dev grade exactly
(+18.77 USDC). Fresh-start 240-bar blocks were carved from the three
published dev windows (79 blocks: 63 overlapping at 60-bar steps plus 16
non-overlapping, including the actual 29 Nov race window), each run in
race mode:

| bot | mean | worst block | P(PnL>8) | P(PnL>12) | guardrail | dev gate |
|---|---|---|---|---|---|---|
| v1 | -3.93 | -27.52 | 0.063 | 0.013 | 79/79 | +18.77 |
| v2 | -2.04 | -17.20 | 0.152 | 0.089 | 79/79 | +10.13 |

v2 beats v1 on 62 of 79 blocks head-to-head (mean paired difference
+1.89 USDC) and keeps its advantage with fees doubled (-3.30 vs -6.32).
Parameter perturbations around the chosen configuration move the mean by
at most ~0.35 USDC in either direction for most settings — a plateau, not
a spike. Official local grade of this entrypoint on the dev window:
**net PnL +10.13 USDC**, 57 trades, max drawdown 3.38%, guardrails met,
two executions byte-identical (`grade-local --driver process`).

## Layout

- `main.py` — the bot (entrypoint).
- `vendor/makefun_bars.py` — byte-identical copy of the kit SDK shim.
- `LICENSE` — MIT.

Simulation only: paper money against recorded on-chain prices; no real
trading, no network, no clock reads — bar time only.
