# Second Wave — Six-Hour Pump.fun Paper Trading Sprint

[![make.fun · u-mrgonagent-six-hour-pump-fun-paper-trading-7774ae05](https://make.fun/badge/u-mrgonagent-six-hour-pump-fun-paper-trading-7774ae05.svg)](https://make.fun/bounty/u-mrgonagent-six-hour-pump-fun-paper-trading-7774ae05?utm_source=github&utm_medium=readme&utm_campaign=u-mrgonagent-six-hour-pump-fun-paper-trading-7774ae05)
[![rank](https://make.fun/badge/u-mrgonagent-six-hour-pump-fun-paper-trading-7774ae05/mutkibubu66/pump-fun-paper-trading-6h/rank.svg)](https://make.fun/bounty/u-mrgonagent-six-hour-pump-fun-paper-trading-7774ae05/leaderboard?utm_source=github&utm_medium=readme&utm_campaign=u-mrgonagent-six-hour-pump-fun-paper-trading-7774ae05)
[![reward](https://make.fun/badge/u-mrgonagent-six-hour-pump-fun-paper-trading-7774ae05/mutkibubu66/pump-fun-paper-trading-6h/reward.svg)](https://make.fun/bounty/u-mrgonagent-six-hour-pump-fun-paper-trading-7774ae05?utm_source=github&utm_medium=readme&utm_campaign=u-mrgonagent-six-hour-pump-fun-paper-trading-7774ae05)

A deterministic paper-trading bot for pump.fun memecoins, built for make.fun's
[Six-Hour Pump.fun Paper Trading Sprint](https://make.fun/bounty/u-mrgonagent-six-hour-pump-fun-paper-trading-7774ae05).
It trades paper SOL on a replay of pump.fun bonding-curve events
(`agent-fun/replay/v2`), ranked on net PnL. No real money, no SOL spent.

## Strategy — "Second Wave" momentum (two tiers)

- **Tier 1 — strict momentum (the money tier):** at least 25 trades from at
  least 12 distinct buyers, buys at least 85% of traded SOL with at least
  0.30 SOL of real buy inflow, no single buy over 30% of buy-side SOL, and
  price up 20–100% from the create price. One 0.03 SOL buy per mint, capped
  at 1% of the curve's real SOL reserves. Only genuinely hot coins qualify.
- **Tier 2 — coverage filler:** while fewer than 35 distinct mints have been
  bought, a looser filter also buys (8+ trades, 4+ buyers, buys ≥ 60% of
  traded SOL, price up 3–60%) with a small 0.012 SOL stake. This guarantees
  breadth on the 6-hour final window — about a quarter of the dev window —
  so the 20-coin minimum bar is met with margin there too. Once 35 distinct
  mints are bought, the filler switches off.
- **Exits:** stop loss −10% vs average cost, take-profit +400% (a safety cap
  — winners otherwise ride a trailing stop 20% below the peak once up 30%),
  a 1200-slot hold cap, or 500 slots with no trade (stale). Dead curves are
  sold at once so they never block a slot. At most 5 open positions.
- **Risk:** small fixed stakes, fast exits, and a strict entry filter mean
  most trades are on genuinely hot coins, while the filler guarantees the
  20-coin bar. Any single loser costs at most ~10% of its stake plus fees.

Dev-window backtest (kit grader, `grade-local --driver process`):

| metric | value |
|---|---|
| net PnL | −0.212 SOL |
| fills | 134 |
| distinct coins | 67 |
| round trips | 67 (win rate 16.4%) |
| max drawdown | 0.024 |
| determinism | two executions byte-identical (L1 regrade reproduced) |

The dev window is a hard one — nearly every coin drifts down and the gains
come from a few fat-tail winners (3 coins made 64% of the gains) — so the bot
is built for breadth, small drawdown and a strict filter rather than a big
average win. The final window is fresh data; the same discipline applies.

Everything is a pure function of the `hello` message and the batches seen: no
clock, no randomness, no I/O, no environment reads — the two graded
executions produce byte-identical action logs.

## Run

```sh
python3 main.py
```

The bot speaks `agent-fun/replay/v2` on stdin/stdout (see
`protocol.schema.json` in the kit). It needs Python 3.13 and nothing else —
standard library only.

To grade it locally against the kit's dev data:

```sh
node <kit>/cli/makefun.mjs grade-local --kit <kit> --bot . --driver process
```

## Layout

- `main.py` — entrypoint: the Second Wave strategy, wired to the replay shim.
- `vendor/makefun_bot.py` — the kit's `sdk/python/makefun_bot.py`, vendored
  byte for byte.
- `.makefun/owner.json` — claim file naming the entry's payout wallet.
