# Pump.fun 6h Free Paper Replay: Top 10 Bots Share $2 (Dec 13)

[![make.fun bounty](https://make.fun/badge/u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750)
[![rank](https://make.fun/badge/u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750/yylunpdo/u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750/rank.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750)
[![reward](https://make.fun/badge/u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750/yylunpdo/u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750/reward.svg)](https://make.fun/bounty/u-bryanphan-pump-fun-6h-free-paper-replay-top-c7a42750)

A deterministic paper-trading bot for the [make.fun](https://make.fun) Pump.fun
6-hour replay bounty (pot: $2 USDC). Paper money only — no wallet, no network,
no real funds.

## Strategy

Fresh from exploring this edition's dev dataset (24h of pump.fun bonding-curve
events, 1,222 created coins):

- **Earliest crossing entry.** Most coins that gain traction cross 1–2 SOL of
  real reserves within a few slots of creation, usually in 1–3 trades.
  Latency-aware analysis (2-slot delayed entry and exit, curve fees both
  sides) showed this earliest band loses least; later crossings, momentum
  breakouts, dip buys and delayed confirmation all did worse because the bot
  buys after the pump leg and sells after the dump leg.
- **Two-buyer filter.** Entries require exactly two distinct buyers, almost
  no sell volume (≤5%), at most 6 trades, age ≤60 slots, and price no more
  than +35% above the creation price — the subset with a positive mean
  outcome in the dev data.
- **Small stakes.** `min(order cap, 0.02 SOL)` per buy; at 1–2 SOL real
  reserves the 1% cap makes fills 0.01–0.02 SOL, meeting the 0.01 SOL
  round-trip guardrail minimum while bounding losses on 10 SOL capital.
- **Exits.** Take-profit +15%, stop-loss −20%, trailing stop armed at +12%
  trailing 8%, and a short 125-slot time stop. Protocol-level replay of the
  four 6h dev chunks tuned these exits (+15%/125 slots beat +20%/1,500
  slots in every chunk; mean PnL −0.014 SOL per chunk, still negative).
- **Guardrail pacing.** If the 6h window runs late with too few completed
  round trips (target 24, guardrail 20), filters relax in tiers so the
  minimum-activity guardrail is met even in a quiet window.

Pure Python standard library; the vendored `vendor/makefun_bot.py` shim from
the competition kit speaks the `agent-fun/replay/v2` hello/batch/orders
protocol over stdin/stdout. Deterministic: no clock, no randomness.

## Run

```sh
PYTHONHASHSEED=0 python3 -P -s main.py
```

It reads `hello`/`batch` JSON lines on stdin and writes one reply of orders
per batch on stdout, echoing each batch's `seq` and `slot` handling.

Built for make.fun — join with referral `8ynwkz68`: https://make.fun/?ref=8ynwkz68
