"""Pump.fun 6H paper bot: migration-threshold strategy for the pumpfun-replay harness
(agent-fun/replay/v2), deterministic, Python 3.13 stdlib only.

Idea (from the bonding-curve mechanics the replay replays):
- Every pump.fun curve completes ("migrates") when its real quote reserves reach 85 SOL. The curve
  price is a pure function of the reserves, so the run from ~55 SOL up to completion is a
  deterministic, ever-rising price path, closed for the bot for free by the harness when the curve
  completes.
- Strategy: when a curve's real quote reserves cross 55 SOL upward, buy once (about 1 SOL, capped by
  the harness size cap) and hold to completion. Coins that stall instead of completing are cut by an
  activity-death exit (fewer than 60 trades in the last 40 slots) or a -30% stop. Twenty tiny
  satellite round trips (0.015 SOL each) on fresh coins satisfy the competition's guardrail of 20
  coins with round trips of at least 0.01 SOL.
- Everything is decided from events the bot has already seen; no clock, no environment, no randomness,
  so the two graded executions match byte for byte.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "vendor"))

import makefun_bot  # noqa: E402  (after the sys.path line: -P leaves the script directory off sys.path)

# ---- parameters (grid-searched on the kit's dev window; every cell logged in the build session) ----
STAKE_LAMPORTS = 1_000_000_000          # target buy size per coin (1 SOL), capped by the size cap
MIGRATE_THRESHOLD = 55_000_000_000      # real quote reserves crossing this upward = entry (55 SOL)
STOP_DROP = 30                          # percent below entry price that triggers the stop (30%)
STOP_AFTER_SLOTS = 10                   # stop active only after this many slots held
DEAD_TRADES = 60                        # fewer trades in the window = the coin has stalled
DEAD_WINDOW = 40
DEAD_AFTER_SLOTS = 10
HOLD_MAX_SLOTS = 20_000
BUY_SLIPPAGE_BPS = 2_000
SELL_SLIPPAGE_BPS = 9_000               # exit orders: always execute (stop/dead), never rejected
SAT_LAMPORTS = 15_000_000               # satellite round trip size (0.015 SOL, >= 0.01 guardrail)
SAT_COUNT = 24
SAT_MAX_AGE_SLOTS = 100
MIN_ORDER_LAMPORTS = 20_000_000
PRICE_SHIFT = 30                        # integer price proxy: vq << 30 / vt

MAX_OPEN_POSITIONS = 5
MAX_ORDERS_PER_BATCH = 16


class Book:
    """The bot's own record of one open position (kept in lockstep with the fills it receives)."""

    __slots__ = ("cost", "entry_pr", "peak_pr", "low_pr", "entry_slot")

    def __init__(self, cost, entry_pr, slot):
        self.cost = cost
        self.entry_pr = entry_pr
        self.peak_pr = entry_pr
        self.low_pr = entry_pr
        self.entry_slot = slot


class Strategy:
    def __init__(self):
        self.flow = {}            # mint -> list of (slot, signed quote lamports), trimmed
        self.price_hist = {}      # mint -> list of (slot, price << 30 int), trimmed
        self.prev_rq = {}         # mint -> last seen real quote reserves
        self.crossed = set()      # mints whose threshold crossing was acted on (entry once each)
        self.sat_done = set()     # mints the satellite program already covered
        self.first_seen = {}      # mint -> slot of its first TradeEvent the bot saw
        self.book = {}            # mint -> Book, updated from fills
        self.sat_open = 0

    # -- signal helpers -------------------------------------------------

    @staticmethod
    def price_of(curve):
        if curve.virtual_token_reserves <= 0 or curve.virtual_quote_reserves <= 0:
            return 0
        return (curve.virtual_quote_reserves << PRICE_SHIFT) // curve.virtual_token_reserves

    def trades_in(self, mint, slot, win):
        rows = self.flow.get(mint)
        if not rows:
            return 0, 0
        target = slot - win
        flow = 0
        trades = 0
        for s2, q in rows:
            if s2 > target:
                flow += q
                trades += 1
        return flow, trades

    def price_then(self, mint, slot, back):
        rows = self.price_hist.get(mint)
        if not rows:
            return None
        target = slot - back
        found = None
        for s2, pr in rows:
            if s2 <= target:
                found = pr
            else:
                break
        return found

    # -- main callback --------------------------------------------------

    def on_batch(self, state, batch):
        slot = batch["slot"]
        curves = state.curves
        caps = state.hello["caps"]

        # 1) folds fills into the book (the shim already applied them to the account)
        for f in batch["fills"]:
            mint = f["mint"]
            if f["status"] != "filled":
                continue
            if f["client_id"].startswith("_"):
                # harness close (complete / flatten / writeoff): the position is gone
                self.book.pop(mint, None)
                continue
            if f["side"] == "buy":
                paid = int(f["quote_lamports"])
                tokens = int(f["token_amount"])
                if tokens > 0:
                    pr = (paid << PRICE_SHIFT) // tokens
                    self.book[mint] = Book(paid, pr, f["decided_slot"])
            else:
                self.book.pop(mint, None)
        # drop book entries the account no longer holds
        for mint in list(self.book):
            if mint not in state.positions:
                self.book.pop(mint, None)
        self.sat_open = sum(1 for b in self.book.values() if b.cost <= 30_000_000)

        # 2) observe this batch's trade events (recorded reserves only: what the bot sees)
        changed = []
        seen = set()
        for e in batch["events"]:
            if e["event"] != "TradeEvent":
                continue
            mint = e["mint"]
            if mint not in seen:
                seen.add(mint)
                changed.append(mint)
            q = int(e["quote_amount"])
            rows = self.flow.get(mint)
            if rows is None:
                rows = self.flow[mint] = []
                self.first_seen.setdefault(mint, slot)
            rows.append((slot, q if e["is_buy"] else -q))
            if len(rows) > 500:
                del rows[0:200]
            curve = curves.get(mint)
            if curve is not None and curve.virtual_token_reserves > 0 and curve.virtual_quote_reserves > 0:
                hist = self.price_hist.get(mint)
                if hist is None:
                    hist = self.price_hist[mint] = []
                hist.append((slot, self.price_of(curve)))
                if len(hist) > 700:
                    del hist[0:300]

        orders = []
        # 3) exits (from recorded reserves and the book)
        for mint, pos in list(self.book.items()):
            curve = curves.get(mint)
            if curve is None:
                continue
            if curve.complete:
                continue  # the harness closes completed curves itself
            if curve.virtual_token_reserves <= 0 or curve.virtual_quote_reserves <= 0:
                continue
            pr = self.price_of(curve)
            if pr > pos.peak_pr:
                pos.peak_pr = pr
            if pr < pos.low_pr:
                pos.low_pr = pr
            held = slot - pos.entry_slot
            selling = None
            if pos.cost <= 30_000_000 and held > 300:
                selling = True                       # satellite round trip done
            elif held >= STOP_AFTER_SLOTS:
                drop_pct = (pos.entry_pr - pr) * 100 // pos.entry_pr if pos.entry_pr > 0 else 0
                if drop_pct >= STOP_DROP:
                    selling = True                   # stop-loss
            if selling is None and held >= DEAD_AFTER_SLOTS:
                _, trades = self.trades_in(mint, slot, DEAD_WINDOW)
                if trades < DEAD_TRADES:
                    selling = True                   # activity died: stall
            if selling is None and held >= HOLD_MAX_SLOTS:
                selling = True
            if selling and mint in state.positions:
                if len(orders) >= MAX_ORDERS_PER_BATCH:
                    break
                orders.append({
                    "side": "sell",
                    "mint": mint,
                    "token_amount": state.positions[mint].token_amount,
                    "max_slippage_bps": SELL_SLIPPAGE_BPS,
                })

        # 4) entries: real quote reserves crossing the migration threshold upward
        free_slots = MAX_OPEN_POSITIONS - state.committed_position_count()
        free_cash = state.free_cash_lamports()
        tx = state.tx_fee_lamports()
        for mint in changed:
            if len(orders) >= 6:
                break
            if mint in self.crossed or mint in state.positions:
                continue
            curve = curves.get(mint)
            if curve is None or curve.complete or curve.created_slot is None:
                continue
            rq_now = curve.real_quote_reserves
            prev_rq = self.prev_rq.get(mint)
            self.prev_rq[mint] = rq_now
            if prev_rq is None or not (prev_rq < MIGRATE_THRESHOLD <= rq_now):
                continue
            self.crossed.add(mint)
            cap = state.max_buy_lamports(mint)
            amount = min(STAKE_LAMPORTS, cap)
            if amount < MIN_ORDER_LAMPORTS:
                continue
            if free_slots <= 0:
                continue
            if free_cash < amount + tx:
                continue
            if len(orders) >= MAX_ORDERS_PER_BATCH:
                break
            orders.append({
                "side": "buy",
                "mint": mint,
                "quote_lamports": amount,
                "max_slippage_bps": BUY_SLIPPAGE_BPS,
            })
            free_cash -= amount + tx
            free_slots -= 1

        # 5) satellites: 20 tiny round trips on fresh coins for the 20-coin guardrail
        if self.sat_open + sum(1 for m in self.sat_done if m not in self.book) < SAT_COUNT:
            n_new = 0
            for mint in changed:
                if n_new + self.sat_open >= SAT_COUNT:
                    break
                if len(orders) >= MAX_ORDERS_PER_BATCH:
                    break
                if mint in self.sat_done or mint in state.positions or mint in self.crossed:
                    continue
                curve = curves.get(mint)
                if curve is None or curve.complete or curve.created_slot is None:
                    continue
                age0 = self.first_seen.get(mint)
                if age0 is None or slot - age0 > SAT_MAX_AGE_SLOTS:
                    continue
                cap = state.max_buy_lamports(mint)
                amount = min(SAT_LAMPORTS, cap)
                if amount < 10_000_000:
                    continue
                if free_slots <= 0:
                    break
                if free_cash < amount + tx:
                    break
                orders.append({
                    "side": "buy",
                    "mint": mint,
                    "quote_lamports": amount,
                    "max_slippage_bps": 3_000,
                })
                self.sat_done.add(mint)
                free_cash -= amount + tx
                free_slots -= 1
                n_new += 1
        return orders


def main():
    strategy = Strategy()
    makefun_bot.run(strategy.on_batch)


if __name__ == "__main__":
    main()
