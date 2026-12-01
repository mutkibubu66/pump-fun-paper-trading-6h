"""Second Wave — a deterministic paper-trading bot for pump.fun memecoins.

Speaks agent-fun/replay/v2 on stdin/stdout via the vendored kit shim
(vendor/makefun_bot.py, byte-identical to the kit's sdk/python/makefun_bot.py).
Pure standard library, no clock, no randomness, no I/O, no environment reads:
every decision is a pure function of the hello message and the batches seen,
so the two graded executions produce byte-identical action logs.

Strategy (fresh design, two-tier momentum):
  * Watch every new curve from its CreateEvent. Track its tape: trade count,
    distinct buyers, buy-side vs sell-side SOL, largest single buy, and the
    price (virtual SOL reserves / virtual token reserves) against the create
    price.
  * TIER 1 — strict momentum (the money tier): at least 25 trades from at
    least 12 distinct buyers, buys at least 85% of traded SOL with at least
    0.30 SOL of real buy inflow, no single buy over 30% of buy-side SOL, and
    price up 20%-100% from the create price. One 0.03 SOL buy per mint,
    capped at 1% of the curve's real SOL reserves. Only genuinely hot coins
    qualify, so the churn of mediocre launches never gets a stake.
  * TIER 2 — coverage filler: while fewer than 35 distinct mints have been
    bought, a looser filter also buys — at least 8 trades from 4 buyers,
    buys at least 60% of traded SOL, no single buy over 45% of buy-side SOL,
    price up 3%-60% from create — with a small 0.012 SOL stake. This exists
    only to guarantee breadth: the final window is 6 hours (about a quarter
    of the dev window), so a strict-only bot could land under the 20-coin
    minimum bar there even when it clears it easily on dev. Once 35 distinct
    mints are bought, the filler switches off and only tier 1 trades.
  * At most 5 open positions (the harness cap), one buy per mint.
  * EXIT a position when any of these fires: stop loss -10% vs average cost,
    take-profit +400% (a safety cap — winners otherwise ride a trailing stop),
    trailing stop 20% below the peak once up 30%, a 1200-slot hold cap, or
    500 slots with no trade on the curve (stale).
    Dead curves (complete, or no reserves left) are sold at once so a dead
    coin can never block one of the five position slots.
  * Sells always sell the whole holding. Buy slippage is capped at 1000 bps,
    sell slippage at 3000 bps so a crashing coin still exits.

Breadth is the point: small stakes, fast exits and a strict entry filter mean
most trades are on genuinely hot coins, while the filler guarantees the
20-coin minimum bar is met with margin on a short final window. Any single
loser costs at most ~10% of its stake plus fees.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402  (after the sys.path line: -P leaves the script dir off sys.path)

SOL = makefun_bot.LAMPORTS_PER_SOL

# Tier 1 (strict momentum) entry parameters.
STAKE_LAMPORTS = 30_000_000            # 0.03 SOL per tier-1 entry
MIN_CAP_LAMPORTS = 10_000_000          # need a >= 0.01 SOL round trip
MAX_SLIPPAGE_BPS = 1000                # 10% on buys
SELL_SLIPPAGE_BPS = 3000               # 30% on sells: a crashing coin must exit
MIN_TRADES = 25
MIN_BUYERS = 12
MIN_BUY_SHARE = 0.85                   # buys / (buys + sells) in SOL
MIN_BUY_SOL = 300_000_000              # at least 0.30 SOL of real buy inflow
MAX_SINGLE_BUY_SHARE = 0.30            # largest single buy / buy-side SOL
MIN_RISE = 1.20                        # price vs create price
MAX_RISE = 2.00
MAX_ENTRY_AGE_SLOTS = 2000

# Tier 2 (coverage filler) entry parameters.
FILLER_STAKE_LAMPORTS = 12_000_000     # 0.012 SOL per filler entry
FILLER_MIN_TRADES = 8
FILLER_MIN_BUYERS = 4
FILLER_MIN_BUY_SHARE = 0.60
FILLER_MAX_SINGLE_BUY_SHARE = 0.45
FILLER_MIN_RISE = 1.03
FILLER_MAX_RISE = 1.60
COVERAGE_TARGET = 35                   # distinct mints bought before filler stops

STOP_LOSS = -0.10
TAKE_PROFIT = 4.00                     # +400% hard cap; winners otherwise ride the trail
TRAIL_TRIGGER = 0.30                   # start trailing once up this much
TRAIL_DROP = 0.20                      # sell when price falls this far off peak
MAX_HOLD_SLOTS = 1200
STALE_SLOTS = 500

# mint -> tape stats, in first-seen order (insertion order is deterministic).
tape = {}
# mint -> entry record for coins we bought: peak price, buy slot, last trade slot.
entries = {}
# Mints already bought once (one entry per mint: breadth over doubling down).
decided = set()


def _price(curve):
    """Lamports per token from virtual reserves, or None when unknown."""
    if curve is None or curve.virtual_token_reserves <= 0:
        return None
    return curve.virtual_quote_reserves / curve.virtual_token_reserves


def _note_trade(mint, ev, slot):
    st = tape.get(mint)
    if st is None:
        return
    sol = int(ev["sol_amount"])
    st["trades"] += 1
    st["last_trade_slot"] = slot
    if ev["is_buy"]:
        st["buy_sol"] += sol
        if sol > st["max_single_buy"]:
            st["max_single_buy"] = sol
        st["buyers"].add(ev["user"])
    else:
        st["sell_sol"] += sol


def _entry_ok(st, price, strict):
    """Does this tape pass the entry filter (strict tier 1, or loose tier 2)?"""
    if strict:
        if st["trades"] < MIN_TRADES or len(st["buyers"]) < MIN_BUYERS:
            return False
        if st["buy_sol"] < MIN_BUY_SOL:
            return False
        min_share, max_single, lo, hi = MIN_BUY_SHARE, MAX_SINGLE_BUY_SHARE, MIN_RISE, MAX_RISE
    else:
        if st["trades"] < FILLER_MIN_TRADES or len(st["buyers"]) < FILLER_MIN_BUYERS:
            return False
        min_share, max_single = FILLER_MIN_BUY_SHARE, FILLER_MAX_SINGLE_BUY_SHARE
        lo, hi = FILLER_MIN_RISE, FILLER_MAX_RISE
    total_sol = st["buy_sol"] + st["sell_sol"]
    if total_sol <= 0:
        return False
    if st["buy_sol"] / total_sol < min_share:
        return False
    if st["buy_sol"] > 0 and st["max_single_buy"] / st["buy_sol"] > max_single:
        return False
    if st["create_price"] is None or st["create_price"] <= 0:
        return False
    rise = price / st["create_price"]
    return lo <= rise <= hi


def on_batch(state, batch):
    slot = batch["slot"]
    caps = state.hello["caps"]
    tx = state.tx_fee_lamports()
    orders = []

    # 1. Fold this batch's events into the tape.
    for ev in batch["events"]:
        kind = ev["event"]
        mint = ev["mint"]
        if kind == "CreateEvent":
            curve = state.curves.get(mint)
            price = _price(curve)
            if mint not in tape:
                tape[mint] = {
                    "create_price": price,
                    "create_slot": slot,
                    "trades": 0,
                    "buy_sol": 0,
                    "sell_sol": 0,
                    "max_single_buy": 0,
                    "buyers": set(),
                    "last_trade_slot": slot,
                }
        elif kind == "TradeEvent":
            _note_trade(mint, ev, slot)
            if mint in entries:
                entries[mint]["last_trade_slot"] = slot
        else:  # CompleteEvent
            tape.pop(mint, None)

    # 2. Exits first, so a freed slot can be reused by an entry this batch.
    #    Iterate held positions in sorted mint order for determinism.
    for mint in sorted(state.positions):
        holding = state.positions[mint]
        curve = state.curves.get(mint)
        price = _price(curve)
        rec = entries.get(mint)
        cost_per_token = holding.cost_lamports / holding.token_amount
        sell = False
        if price is None or curve is None or curve.complete:
            sell = True  # dead curve: never block a slot
        else:
            ret = price / cost_per_token - 1.0
            if rec is not None:
                if price > rec["peak"]:
                    rec["peak"] = price
                if ret <= STOP_LOSS or ret >= TAKE_PROFIT:
                    sell = True
                elif ret >= TRAIL_TRIGGER and price <= rec["peak"] * (1.0 - TRAIL_DROP):
                    sell = True
                elif slot - rec["buy_slot"] >= MAX_HOLD_SLOTS:
                    sell = True
                elif slot - rec["last_trade_slot"] >= STALE_SLOTS:
                    sell = True
            else:
                # Position with no entry record (should not happen): sell.
                sell = True
        if sell and len(orders) < caps["max_orders_per_batch"]:
            orders.append({
                "side": "sell",
                "mint": mint,
                "token_amount": holding.token_amount,
                "max_slippage_bps": SELL_SLIPPAGE_BPS,
            })
            entries.pop(mint, None)

    # 3. Entries: scan the tape in first-seen order. Tier 1 first; the tier 2
    #    filler only runs while distinct mints bought are under the target.
    free = state.free_cash_lamports()
    # Exits above free a slot only once their fills arrive; count sells sent
    # this batch as freeing slots too, since the harness reports them next batch.
    sells_sent = {o["mint"] for o in orders if o["side"] == "sell"}
    open_now = state.committed_position_count() - len(sells_sent)
    for mint in list(tape):
        if len(orders) >= caps["max_orders_per_batch"]:
            break
        if open_now >= caps["max_open_positions"]:
            break
        if mint in decided or mint in state.positions or mint in entries:
            continue
        st = tape[mint]
        if slot - st["create_slot"] > MAX_ENTRY_AGE_SLOTS:
            continue
        curve = state.curves.get(mint)
        if curve is None or curve.complete:
            continue
        price = _price(curve)
        if price is None:
            continue
        strict = _entry_ok(st, price, True)
        if strict:
            stake = STAKE_LAMPORTS
        elif len(decided) < COVERAGE_TARGET and _entry_ok(st, price, False):
            stake = FILLER_STAKE_LAMPORTS
        else:
            continue
        cap = state.max_buy_lamports(mint)
        if cap < MIN_CAP_LAMPORTS:
            continue
        amount = min(cap, stake)
        if free < amount + tx:
            continue
        orders.append({
            "side": "buy",
            "mint": mint,
            "quote_lamports": amount,
            "max_slippage_bps": MAX_SLIPPAGE_BPS,
        })
        decided.add(mint)
        entries[mint] = {
            "peak": price,
            "buy_slot": slot,
            "last_trade_slot": slot,
        }
        free -= amount + tx
        open_now += 1

    return orders


if __name__ == "__main__":
    makefun_bot.run(on_batch)
