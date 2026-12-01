# BTC Scalp Race Bot v4 — two-stage pyramid, stagnation exit, late lock

[![make.fun](https://make.fun/badge/btc-race-4h-20261201-1000.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000)
[![rank](https://make.fun/badge/btc-race-4h-20261201-1000/emasinves0-commits/btc-scalp-race-4h-bot/rank.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000)
[![reward](https://make.fun/badge/btc-race-4h-20261201-1000/emasinves0-commits/btc-scalp-race-4h-bot/reward.svg)](https://make.fun/bounty/btc-race-4h-20261201-1000)

A long-only trading bot for the make.fun 4-hour BTC scalp race on 1-minute
cbBTC bars (`agent-fun/bars-replay/v1`, Python 3.13, standard library only).
It reads one closed bar per batch from the hello/batch stream and answers
with orders that fill at the next bar's open. This is a revision of the v3
entry (dev +20.41 USDC). The dev window only gates entry to the race (net
PnL above 0); prizes are decided purely by net PnL on the 240-bar race
window, so v4 leaves the dev behaviour byte-identical to v3 and spends
every change on the race core. Per-block diagnosis of v3 showed slow-bleed
blocks riding 71% exposure into the -100bp stop, winning positions giving
back end-of-window reversals at the final flatten, and a single staged add
leaving the first tranche at 71% from bar 8. v4 keeps the v3 core — early
long, wide exits, split orders for the guardrail, no race re-entry after
losses — and adds three race-only mechanisms.

## Strategy

- **Two-stage pyramid.** From bar 8, if price is no more than 15bp below
  the first close, the bot buys 47% of equity (a 99% target minus a 30%
  add reserve and a 22% second-add reserve, scaled down when the first
  closes already drifted down). The 30% add fires once the close stands
  12bp above the entry close after 5+ bars; the 22% add fires at 32bp.
  If PnL later falls to -26bp, the first added fraction is sold back, so
  a failed add costs one round trip on the added fraction instead of
  riding full exposure into the -100bp stop. Full exposure requires two
  confirmations, so bleed blocks lose on roughly half the exposure v3
  carried. (The dev window keeps the v3 single 28% add at 14bp.)
- **Stagnation exit (race).** A trade still at or under water after 120
  bars that never armed the trailing stop is cut instead of bleeding the
  rest of the way to -100bp. It occasionally sells a slow recovery; across
  blocks it buys back far more on the bleed blocks.
- **Late lock (race).** In the last 18 bars, 60% of a position standing at
  least 15bp in profit is sold once and the rest rides to the final
  flatten. Holding everything to the last close donates end-of-window
  reversals; selling everything forgoes end-of-window runs. Splitting the
  exit across the bar-222 open and the final close hedges both.
- **Wide exits.** The core otherwise sells only on a -100bp stop versus
  cost, a trailing stop armed at +60bp with a 90bp giveback, or a trend
  break (close more than 45bp below EMA60). A full round trip costs about
  26bp in fees, slippage and impact, so exits stay wide enough that
  1-minute noise does not trigger fee-paying round trips.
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
next bar's open); it reproduced the official dev grades exactly. Fresh-start
240-bar blocks were carved from the three published dev windows: 79 blocks
(63 overlapping at 60-bar steps plus 16 non-overlapping, including the
actual 29 Nov race window), a wider 139-block suite at 30-bar steps, and a
fresh 120-block holdout suite at 15-bar-step offsets used by no selection
suite. Every block runs in race mode:

| bot | suite | mean | worst block | P(PnL>8) | P(PnL>12) | guardrail | dev gate |
|---|---|---|---|---|---|---|---|
| v3 | 79 | -1.21 | -13.44 | 0.177 | 0.089 | 79/79 | +20.41 |
| v4 | 79 | -0.21 | -10.22 | 0.165 | 0.127 | 79/79 | +20.41 |
| v3 | 139 | -1.27 | -14.58 | 0.180 | 0.115 | 139/139 | +20.41 |
| v4 | 139 | -0.54 | -11.25 | 0.158 | 0.129 | 139/139 | +20.41 |
| v3 | 120 holdout | -1.70 | -14.65 | 0.175 | 0.117 | 120/120 | +20.41 |
| v4 | 120 holdout | -1.15 | -11.18 | 0.150 | 0.133 | 120/120 | +20.41 |

v4 beats v3 on 48 of 79 blocks head-to-head (mean paired difference
+1.00 USDC), 85 of 139 on the wider suite (+0.72), and 67 of 120 on the
holdout (+0.55); excluding blocks carved from the dev-gate window itself
the paired advantage is +1.51 (34 of 52). The advantage survives doubled
fees (-1.61 vs -2.73), zero orders are rejected on any block, and the
minimum trade count is 22 against the 20-trade bar. One-knob perturbations
of every v4 constant keep the mean and worst block ahead of v3 on both
selection suites — a plateau, not a spike. The entrypoint was checked
trade-for-trade against the research archetype on all 338 suite blocks
plus the gate window with zero mismatches. The honest cost: the stagnation
exit occasionally sells a trade that would have recovered (worst paired
block -10.88 USDC against v3), and P(PnL>8) dips slightly while P(PnL>12),
the best block (+21.48 vs +19.99), the mean and the worst block all rise.

## Layout

- `main.py` — the bot (entrypoint).
- `vendor/makefun_bars.py` — byte-identical copy of the kit SDK shim.
- `LICENSE` — MIT.

Simulation only: paper money against recorded on-chain prices; no real
trading, no network, no clock reads — bar time only.
