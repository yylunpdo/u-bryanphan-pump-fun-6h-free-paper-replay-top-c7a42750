"""Early-crossing scalper for the Pump.fun 6h paper replay (agent-fun/replay/v2).

Fresh strategy from exploring this edition's dev dataset (24h, 1,222 created
coins, 128,058 events):

- Most coins that ever gain traction cross 1-2 SOL of real reserves within a
  handful of slots of creation, usually in 1-3 trades (a dev/bundle buy).
  Latency-aware outcome analysis (entry and exit both delayed 2 slots, 1.25%
  curve fees each side) showed that earliest crossing band loses least, and
  the subset with exactly two distinct buyers and almost no sell volume was
  the only early-entry subset with a positive mean outcome at a +20%/-20%
  take-profit/stop-loss. Later entries (crossing 5, 10, 20+ SOL, momentum
  breakouts, dip buys after a peak, delayed confirmation) were all worse:
  with 2-slot latency the bot systematically buys after the pump leg and
  sells after the dump leg.
- Winners that run far are rare, so a modest take-profit plus a trailing
  stop (armed at +12%, trailing 8%) keeps the occasional runner while the
  -20% stop and a short 125-slot time stop cut the many coins that fade.
  Protocol-level replay of the four 6h dev chunks (own driver in /tmp,
  2-slot latency, curve fees) tuned these exits: +15% take-profit with a
  125-slot time stop beat +20%/1,500 slots in every chunk (mean PnL
  -0.014 SOL vs -0.032 SOL per 6h chunk; still negative, reported as-is).
- Stake is deliberately small: min(order cap, 0.02 SOL). The cap is 1% of
  real reserves, so at 1-2 SOL real the fill is 0.01-0.02 SOL, which also
  satisfies the guardrail minimum buy of 0.01 SOL per round trip. Small
  stakes bound the loss when the edge is thin and keep drawdown far below
  the 50% guardrail on 10 SOL capital.
- Guardrail pacing: the entry needs round trips on at least 20 coins. If
  elapsed slots suggest the 6h window (~54,000 slots) is running out with
  too few completed round trips, the buyer/sell-flow filters relax in tiers
  so the guardrail is met even in a quiet window.

Paper trading only: no wallet, no network, deterministic (no clock, no
randomness, sorted iteration wherever order could matter).
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402

SOL = makefun_bot.LAMPORTS_PER_SOL

# Entry band: real reserves (lamports) at decision time.
REAL_MIN = 1 * SOL
REAL_MAX = 5 * SOL // 2  # 2.5 SOL
MAX_AGE_SLOTS = 60
MAX_TRADES = 6
MAX_MOMENTUM = 0.35  # price vs creation price; do not chase a leg already run
STAKE_LAMPORTS = 2 * SOL // 100  # 0.02 SOL
MIN_BUY_LAMPORTS = SOL // 100  # 0.01 SOL guardrail minimum

TAKE_PROFIT = 0.15
STOP_LOSS = -0.20
TRAIL_ARM = 0.12
TRAIL = 0.08
HOLD_SLOTS = 125

MAX_SLIPPAGE_BPS = 3000

# Guardrail pacing over an assumed ~54,000-slot (6h) window.
TARGET_ROUND_TRIPS = 24
RELAX_SLOT = 30000
DESPERATE_SLOT = 45000


class Coin:
    __slots__ = ("created_slot", "trades", "buyers", "buy_vol", "sell_vol",
                 "first_price", "entered")

    def __init__(self, created_slot):
        self.created_slot = created_slot
        self.trades = 0
        self.buyers = set()
        self.buy_vol = 0
        self.sell_vol = 0
        self.first_price = None
        self.entered = False


coins = {}
positions_meta = {}  # mint -> dict(entry_slot, entry_price, peak_price)
first_slot = None
completed_round_trips = 0
bought_mints = set()


def curve_price(curve):
    if curve is None or curve.virtual_token_reserves <= 0:
        return None
    return curve.virtual_quote_reserves / curve.virtual_token_reserves


def note_events(state, batch):
    """Fold this batch's events into per-coin stats; return mints that traded."""
    traded = []
    for e in batch["events"]:
        mint = e["mint"]
        kind = e["event"]
        if kind == "CreateEvent":
            if mint not in coins:
                coins[mint] = Coin(e["slot"])
            curve = state.curves.get(mint)
            price = curve_price(curve)
            if price is not None and coins[mint].first_price is None:
                coins[mint].first_price = price
        elif kind == "TradeEvent":
            coin = coins.get(mint)
            if coin is None:
                # First seen via a trade: age unknown, treat as just created
                # only if the shim also has no creation slot for it.
                curve = state.curves.get(mint)
                created = curve.created_slot if curve is not None else None
                coin = Coin(created if created is not None else e["slot"])
                coins[mint] = coin
            coin.trades += 1
            sol = int(e.get("sol_amount") or 0)
            if e.get("is_buy"):
                coin.buy_vol += sol
                user = e.get("user")
                if user:
                    coin.buyers.add(user)
            else:
                coin.sell_vol += sol
            if coin.first_price is None:
                price = curve_price(state.curves.get(mint))
                if price is not None:
                    coin.first_price = price
            traded.append(mint)
    return traded


def note_fills(batch):
    global completed_round_trips
    for f in batch["fills"]:
        mint = f.get("mint")
        if f.get("status") != "filled":
            continue
        if f.get("side") == "sell" and mint in bought_mints:
            completed_round_trips += 1
            bought_mints.discard(mint)
            positions_meta.pop(mint, None)


def exit_orders(state, batch, budget):
    orders = []
    pending_sells = {p.order["mint"] for p in state.pending.values()
                     if p.order["side"] == "sell"}
    for mint in sorted(state.positions):
        if len(orders) >= budget:
            break
        if mint in pending_sells:
            continue
        curve = state.curves.get(mint)
        if curve is None or curve.complete:
            continue  # harness closes completed curves itself
        price = curve_price(curve)
        if price is None:
            continue
        meta = positions_meta.get(mint)
        if meta is None:
            holding = state.positions[mint]
            entry = holding.cost_lamports / holding.token_amount \
                if holding.token_amount else price
            meta = {"entry_slot": batch["slot"], "entry_price": entry,
                    "peak_price": price}
            positions_meta[mint] = meta
        meta["peak_price"] = max(meta["peak_price"], price)
        ret = price / meta["entry_price"] - 1.0
        age = batch["slot"] - meta["entry_slot"]
        trailing = (meta["peak_price"] / meta["entry_price"] - 1.0 >= TRAIL_ARM
                    and price <= meta["peak_price"] * (1.0 - TRAIL))
        if ret >= TAKE_PROFIT or ret <= STOP_LOSS or trailing or age >= HOLD_SLOTS:
            orders.append({
                "side": "sell",
                "mint": mint,
                "token_amount": state.positions[mint].token_amount,
                "max_slippage_bps": MAX_SLIPPAGE_BPS,
            })
    return orders


def entry_orders(state, batch, traded, budget):
    global first_slot
    if first_slot is None:
        first_slot = batch["slot"]
    elapsed = batch["slot"] - first_slot
    in_flight = completed_round_trips + len(state.positions) + sum(
        1 for p in state.pending.values() if p.order["side"] == "buy")
    desperate = elapsed >= DESPERATE_SLOT and in_flight < TARGET_ROUND_TRIPS
    relaxed = elapsed >= RELAX_SLOT and in_flight < TARGET_ROUND_TRIPS

    caps = state.hello["caps"]
    slots_free = caps["max_open_positions"] - state.committed_position_count()
    free = state.free_cash_lamports()
    tx = state.tx_fee_lamports()
    orders = []
    seen = set()
    for mint in traded:
        if len(orders) >= budget or slots_free <= 0:
            break
        if mint in seen or mint in state.positions:
            continue
        seen.add(mint)
        coin = coins.get(mint)
        curve = state.curves.get(mint)
        if coin is None or curve is None or curve.complete or coin.entered:
            continue
        if curve.created_slot is None:
            continue  # only coins whose creation we witnessed
        age = batch["slot"] - curve.created_slot
        if age > (MAX_AGE_SLOTS if not desperate else 600):
            continue
        if coin.trades > (MAX_TRADES if not desperate else 40):
            continue
        real = curve.real_quote_reserves
        if not (REAL_MIN <= real <= (REAL_MAX if not desperate else 20 * SOL)):
            continue
        buyers = len(coin.buyers)
        if desperate:
            if buyers < 1:
                continue
        elif relaxed:
            if not (1 <= buyers <= 8):
                continue
        elif buyers != 2:
            continue
        total_vol = coin.buy_vol + coin.sell_vol
        sell_frac = coin.sell_vol / total_vol if total_vol else 0.0
        if sell_frac > (0.05 if not desperate else 0.35):
            continue
        price = curve_price(curve)
        if price is None:
            continue
        if coin.first_price and price / coin.first_price - 1.0 > MAX_MOMENTUM \
                and not desperate:
            continue
        amount = min(STAKE_LAMPORTS, state.max_buy_lamports(mint))
        if amount < MIN_BUY_LAMPORTS or free < amount + tx:
            continue
        coin.entered = True
        bought_mints.add(mint)
        positions_meta[mint] = {"entry_slot": batch["slot"],
                                "entry_price": price, "peak_price": price}
        orders.append({
            "side": "buy",
            "mint": mint,
            "quote_lamports": amount,
            "max_slippage_bps": MAX_SLIPPAGE_BPS,
        })
        free -= amount + tx
        slots_free -= 1
    return orders


def on_batch(state, batch):
    note_fills(batch)
    traded = note_events(state, batch)
    budget = state.hello["caps"]["max_orders_per_batch"]
    orders = exit_orders(state, batch, budget)
    orders += entry_orders(state, batch, traded, budget - len(orders))
    return orders


if __name__ == "__main__":
    makefun_bot.run(on_batch)
