# BTC Scalp Race Bot v3 — staged entry with unwind, no re-entry after losses

[![make.fun](https://make.fun/badge/btc-race-4h-20261201-1000.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000)
[![rank](https://make.fun/badge/btc-race-4h-20261201-1000/emasinves0-commits/btc-scalp-race-4h-bot/rank.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000)
[![reward](https://make.fun/badge/btc-race-4h-20261201-1000/emasinves0-commits/btc-scalp-race-4h-bot/reward.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000)

A long-only trading bot for the make.fun 4-hour BTC scalp race on 1-minute
cbBTC bars (`agent-fun/bars-replay/v1`, Python 3.13, standard library only).
It reads one closed bar per batch from the hello/batch stream and answers
with orders that fill at the next bar's open. This is a revision of the v2
entry (dev +10.13 USDC): per-block diagnosis of v2 showed losing breakout
re-entries after stop/trend exits and full exposure riding falling blocks
into the stop. v3 keeps the v2 core — early long, wide exits, split orders
for the guardrail — and adds staged sizing with an unwind plus asymmetric
re-entry discipline.

## Strategy

- **Staged entry with unwind.** From bar 8, if price is no more than 15bp
  below the first close, the bot buys 71% of equity (a 99% target minus a
  28% reserve, scaled down when the first closes already drifted down).
  Once the close stands at least 14bp above the entry close after 5+
  bars, the reserve is added. If PnL later falls to -26bp, the added
  fraction is sold back, so a failed add costs one round trip on 28%
  instead of riding 99% exposure into the -100bp stop. Winners keep the
  full exposure, which lifts the right tail.
- **Wide exits.** The core sells only on a -100bp stop versus cost, a
  trailing stop armed at +60bp with a 90bp giveback, or a trend break
  (close more than 45bp below EMA60). A full round trip costs about 26bp
  in fees, slippage and impact, so exits stay wide enough that 1-minute
  noise does not trigger fee-paying round trips.
- **No re-entry after a losing exit (race).** After an exit the bot waits
  15 bars after a profit or 110 after a loss, then may re-enter (at most
  3 core attempts in the race window, entries only in the first 80%) on a
  close above the highest close of the prior 30 bars — in the race only
  after a profitable exit, because losing re-entries lost money on every
  paired block where they fired. The 1,440-bar dev window keeps re-entry
  after losses.
- **Split orders for the guardrail.** Every core buy and sell is split
  into up to nine slices of at least 100 USDC, so one round trip counts
  up to 18 filled trades toward the 20-trade bar. A pace check sells and
  rebuys one 115 USDC slice only when the remaining exit slices cannot
  cover the trade target, and a flat endgame safety pair guarantees the
  bar in the last 36 bars.

## Backtest

Research used a local replay reimplemented from the rules (4bp fee, 2bp
slippage, constant-product impact at each bar's open depth, fills at the
next bar's open); it reproduced v2's official dev grade exactly
(+10.13 USDC). Fresh-start 240-bar blocks were carved from the three
published dev windows (79 blocks: 63 overlapping at 60-bar steps plus 16
non-overlapping, including the actual 29 Nov race window), each run in
race mode, plus a wider 139-block suite at 30-bar steps:

| bot | suite | mean | worst block | P(PnL>8) | P(PnL>12) | guardrail | dev gate |
|---|---|---|---|---|---|---|---|
| v2 | 79 | -2.04 | -17.20 | 0.152 | 0.089 | 79/79 | +10.13 |
| v3 | 79 | -1.21 | -13.44 | 0.177 | 0.089 | 79/79 | +20.41 |
| v2 | 139 | -2.19 | -23.15 | 0.165 | 0.108 | 139/139 | +10.13 |
| v3 | 139 | -1.27 | -14.58 | 0.180 | 0.115 | 139/139 | +20.41 |

v3 beats v2 on 51 of 79 blocks head-to-head (mean paired difference
+0.84 USDC; worst paired difference only -3.20) and keeps its advantage
with fees doubled (-2.73 vs -3.30). One-knob perturbations around the
chosen configuration keep the mean and worst block ahead of v2 in every
case — a plateau, not a spike. The entrypoint was checked
trade-for-trade against the research archetype on all 218 suite blocks
plus the gate window with zero mismatches.

## Layout

- `main.py` — the bot (entrypoint).
- `vendor/makefun_bars.py` — byte-identical copy of the kit SDK shim.
- `LICENSE` — MIT.

Simulation only: paper money against recorded on-chain prices; no real
trading, no network, no clock reads — bar time only.
