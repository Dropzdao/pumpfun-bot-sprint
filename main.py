"""Probe-and-Trail: a pump.fun bonding-curve replay bot (agent-fun/replay/v2).

Idea, in one paragraph: most fresh pump.fun coins die fast, a few run hard.
This bot buys only a small probe of a coin whose opening tape already shows
real, broad buying (several distinct buyers, net SOL flowing in, price up a
little but not parabolic, creator still holding), then lets winners run with a
staged exit ladder -- take half off at +30%, the rest at +80% or on a trailing
stop once up 25% -- and cuts losers at -25% or after a short max hold. Every
rule is a pure function of the batches the harness sends: no clock, no
randomness, no network, no file reads, so the two graded executions produce
byte-identical action logs.

How the protocol shapes the design (hello, batch, orders, slot):
- The hello message carries the capital (10 SOL), the caps (at most 5 open
  positions, at most 16 orders per batch, each buy at most 100 bps -- 1% -- of
  a curve's real SOL reserve), the latency (2 slots: an order decided on this
  batch's slot executes on reserves two slots later) and the fees (95 bps
  protocol + 30 bps creator on every trade, plus 105,000 lamports of tx fee
  per order). A 0.04 SOL probe therefore pays about 0.0005 SOL of trade fees
  plus 0.000105 SOL of tx fee on the way in, and the same again on the way
  out, so a round trip needs roughly a +4% move just to break even -- hence
  the +30% first take-profit, not a scalp.
- Each batch carries the events since the last one (CreateEvent / TradeEvent /
  CompleteEvent), marks with the latest reserves, fills for orders decided
  earlier, and the account (cash and positions). The bot answers every batch
  with one reply listing its orders for that slot; an empty list is a valid
  reply. Orders the market refuses (size cap, cash, slippage) come back as
  rejected fills, never as errors.
- Price is read off a curve's virtual reserves: quote / token. A position's
  value is its token amount times that price, and its cost is what the
  account reports, so value / cost is the return the exit ladder watches.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402  (after the sys.path line: -P leaves the script directory off sys.path)

SOL = makefun_bot.LAMPORTS_PER_SOL

# --- sizing -----------------------------------------------------------------
PROBE_LAMPORTS = 40_000_000          # 0.04 SOL per first buy
MIN_BUY_LAMPORTS = 12_000_000       # never send a buy smaller than this
MAX_SLIPPAGE_BPS = 10_000           # wide: never lose a fill to latency drift

# --- entry filters ----------------------------------------------------------
MIN_AGE_SLOTS = 3                   # let the opening tape form first
MAX_AGE_SLOTS = 1200                # ~8 minutes; older coins are someone else's trade
MIN_TRADES = 6
MIN_BUYERS = 4
MIN_REAL_SOL = 1_000_000_000        # 1 SOL of real reserve: enough depth to exit
MAX_REAL_SOL = 70_000_000_000       # near completion (~85 SOL): no upside left
MIN_NET_FLOW = 300_000_000          # 0.3 SOL net bought over the recent tape
MIN_RUNUP_BPS = 300                 # price up at least 3% from create
MAX_RUNUP_BPS = 6000                # ...but not more than 60%: already parabolic
MAX_TOP_BUYER_SHARE_BPS = 5000      # one wallet may not own half the buying
TAPE_LEN = 15                       # trades kept per curve for the entry read

# --- exits ------------------------------------------------------------------
TP1_BPS = 3000                      # +30%: sell half
TP1_PART_BPS = 5000                 # ...half of the tokens
TP2_BPS = 8000                      # +80%: sell the rest
TRAIL_ARM_BPS = 2500                # trailing stop arms once up 25%
TRAIL_BPS = 1200                    # ...then exit on a 12% fall from the peak
STOP_BPS = -2500                    # -25% from cost: cut the loser
MAX_HOLD_SLOTS = 1500               # ~10 minutes, then out whatever the price
STALE_SLOTS = 400                   # no trade for this long: the coin is dead

# --- per-curve tape ---------------------------------------------------------
# Kept in insertion order (first-seen order); never iterated as a set, so the
# reply for a batch is a deterministic function of the batches before it.
curves = {}   # mint -> dict(tape, buyers, creator, create_price, ...)


def _price(curve):
    """SOL per token from virtual reserves; 0 when the curve has no reserves."""
    vt = curve.virtual_token_reserves
    vq = curve.virtual_quote_reserves
    if vt <= 0 or vq <= 0:
        return 0.0
    return vq / vt


def _note_trade(mint, ev, slot):
    """Fold one TradeEvent into the curve's tape (called for every trade in
    the batch before any entry or exit decision is made on it)."""
    c = curves.get(mint)
    if c is None:
        c = curves[mint] = {
            "created_slot": None,
            "creator": None,
            "create_price": 0.0,
            "tape": [],          # (signed sol lamports, user, is_buy)
            "buyers": {},        # user -> lamports bought
            "buy_sol": 0,
            "sell_sol": 0,
            "creator_sold": False,
            "last_trade_slot": slot,
            "decided": False,    # an entry was already decided on this coin
            "entries": 0,        # entries taken on this coin so far
        }
    sol = int(ev["sol_amount"])
    is_buy = bool(ev["is_buy"])
    user = ev["user"]
    c["tape"].append((sol if is_buy else -sol, user, is_buy))
    if len(c["tape"]) > TAPE_LEN:
        c["tape"].pop(0)
    if is_buy:
        c["buy_sol"] += sol
        c["buyers"][user] = c["buyers"].get(user, 0) + sol
    else:
        c["sell_sol"] += sol
        if c["creator"] is not None and user == c["creator"]:
            c["creator_sold"] = True
    c["last_trade_slot"] = slot
    return c


def _entry_ok(state, mint, slot):
    """True when the tape says this fresh coin is worth a probe buy."""
    c = curves.get(mint)
    if c is None or c["decided"]:
        return False
    curve = state.curves.get(mint)
    if curve is None or curve.complete:
        return False
    if c["created_slot"] is None:
        return False
    age = slot - c["created_slot"]
    if age < MIN_AGE_SLOTS or age > MAX_AGE_SLOTS:
        return False
    if c["creator_sold"]:
        return False
    if len(c["tape"]) < MIN_TRADES:
        return False
    if len(c["buyers"]) < MIN_BUYERS:
        return False
    if curve.real_quote_reserves < MIN_REAL_SOL:
        return False
    if curve.real_quote_reserves > MAX_REAL_SOL:
        return False
    net = 0
    for signed, _user, _buy in c["tape"]:
        net += signed
    if net < MIN_NET_FLOW:
        return False
    # No single wallet may dominate the buying (a bundled launch in disguise).
    top = 0
    for v in c["buyers"].values():
        if v > top:
            top = v
    if c["buy_sol"] > 0 and top * 10_000 // c["buy_sol"] > MAX_TOP_BUYER_SHARE_BPS:
        return False
    # Price must have risen a little from create, but not run away.
    price = _price(curve)
    if c["create_price"] <= 0.0 or price <= 0.0:
        return False
    runup_bps = int((price / c["create_price"] - 1.0) * 10_000)
    if runup_bps < MIN_RUNUP_BPS or runup_bps > MAX_RUNUP_BPS:
        return False
    return True


def on_batch(state, batch):
    caps = state.hello["caps"]
    tx = state.tx_fee_lamports()
    slot = batch["slot"]
    orders = []

    # 1) Fold this batch's events into the tapes first: CreateEvents register
    #    the creator and the create price, TradeEvents extend the tape.
    for e in batch["events"]:
        mint = e["mint"]
        if e["event"] == "CreateEvent":
            c = curves.get(mint)
            if c is None:
                c = curves[mint] = {
                    "created_slot": e["slot"],
                    "creator": e["creator"],
                    "create_price": 0.0,
                    "tape": [],
                    "buyers": {},
                    "buy_sol": 0,
                    "sell_sol": 0,
                    "creator_sold": False,
                    "last_trade_slot": e["slot"],
                    "decided": False,
                    "entries": 0,
                }
            else:
                c["created_slot"] = e["slot"]
                c["creator"] = e["creator"]
            vt = int(e["virtual_token_reserves"])
            vq = int(e["virtual_sol_reserves"])
            if vt > 0 and vq > 0:
                c["create_price"] = vq / vt
        elif e["event"] == "TradeEvent":
            _note_trade(mint, e, e["slot"])
        else:  # CompleteEvent: the curve is done; the replay closes it.
            c = curves.get(mint)
            if c is not None:
                c["decided"] = True

    free = state.free_cash_lamports()
    slots_open = caps["max_open_positions"] - state.committed_position_count()

    # 2) Exits first: a position that must go out uses this batch's orders
    #    before any new probe is considered.
    for mint, holding in list(state.positions.items()):
        curve = state.curves.get(mint)
        if curve is None or curve.complete:
            continue
        c = curves.get(mint)
        price = _price(curve)
        if price <= 0.0 or holding.cost_lamports <= 0:
            continue
        value = holding.token_amount * price
        ret_bps = int((value / holding.cost_lamports - 1.0) * 10_000)
        if c is None:
            continue
        # Track the peak return for the trailing stop.
        if ret_bps > c.get("peak_bps", -10_000_000):
            c["peak_bps"] = ret_bps
        sell_part = 0  # bps of tokens to sell this batch, 0 = hold
        reason = None
        if ret_bps <= STOP_BPS:
            sell_part, reason = 10_000, "stop"
        elif c.get("creator_sold"):
            sell_part, reason = 10_000, "creator-sold"
        elif slot - c["last_trade_slot"] >= STALE_SLOTS:
            sell_part, reason = 10_000, "stale"
        elif c.get("entry_slot") is not None and slot - c["entry_slot"] >= MAX_HOLD_SLOTS:
            sell_part, reason = 10_000, "max-hold"
        elif ret_bps >= TP2_BPS:
            sell_part, reason = 10_000, "tp2"
        elif ret_bps >= TP1_BPS and not c.get("tp1_done"):
            sell_part, reason = TP1_PART_BPS, "tp1"
        elif c.get("peak_bps", 0) >= TRAIL_ARM_BPS and ret_bps <= c["peak_bps"] - TRAIL_BPS:
            sell_part, reason = 10_000, "trail"
        if sell_part == 0:
            continue
        amount = holding.token_amount * sell_part // 10_000
        if amount <= 0:
            continue
        if len(orders) >= caps["max_orders_per_batch"]:
            break
        orders.append({"side": "sell", "mint": mint, "token_amount": amount,
                       "max_slippage_bps": MAX_SLIPPAGE_BPS})
        if reason == "tp1":
            c["tp1_done"] = True
        else:
            # A full exit: the coin is done for this run (no re-entry).
            c["decided"] = True

    # 3) Entries: fresh coins whose tape qualifies, in the order their
    #    CreateEvents arrived, while positions, orders and cash allow.
    for e in batch["events"]:
        if e["event"] != "TradeEvent":
            continue
        mint = e["mint"]
        if not _entry_ok(state, mint, slot):
            continue
        if slots_open <= 0 or len(orders) >= caps["max_orders_per_batch"]:
            break
        cap = state.max_buy_lamports(mint)
        if cap < MIN_BUY_LAMPORTS:
            continue
        amount = PROBE_LAMPORTS if PROBE_LAMPORTS < cap else cap
        if free < amount + tx:
            continue
        orders.append({"side": "buy", "mint": mint, "quote_lamports": amount,
                       "max_slippage_bps": MAX_SLIPPAGE_BPS})
        c = curves[mint]
        c["decided"] = True
        c["entries"] += 1
        c["entry_slot"] = slot
        c["peak_bps"] = -10_000_000
        c["tp1_done"] = False
        free -= amount + tx
        slots_open -= 1

    return orders


if __name__ == "__main__":
    makefun_bot.run(on_batch)
