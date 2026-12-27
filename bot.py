"""Live bot for predicted-options-all-week-01 (runs outside the sandbox).

Strategy: small-premium long-volatility strangle ladder.
  * Universe: Deribit BTC_USDC and ETH_USDC options listed on predicted.gg.
  * Expiry: only the longest-dated expiry per underlying (slowest theta
    bleed over the one-week race window, least pin risk at expiry).
  * Strikes: calls and puts roughly 10%, 15% and 20% out of the money,
    three per side per underlying -> 12 orders in total, which clears the
    >=10 option-fill hard gate with a little headroom if one is refused.
  * Sizing: each order spends about 1.25% of account equity in premium,
    so the whole ladder risks ~15% of equity at most. Long options can
    only lose the premium paid, so worst case is bounded and there is no
    liquidation path from these positions. That suits the gamma=10 MPPM
    score, which punishes variance hard: small, diversified premium bets
    on a large move, rather than one leveraged lottery ticket.
  * Liquidity guard: skip any contract whose quoted spread is wider than
    5% of its mid. Above 5% predicted.gg adds 10% of the spread to the
    fill, and above 10% it refuses the order outright.
  * Every order is tagged client_order_id "mf1.<commit8>.<n>" and sent
    with asset_class "option" only -- no spot/perp hedge, which would be
    an out-of-class fill and fail the options-only gate.

Standard library only. No network happens at import time; the pure
helpers below (parsing, strike choice, spread filter, sizing, tagging)
are unit-tested in test_bot.py.

Environment:
  CT_API_KEY   predicted.gg API key (required for live runs)
  COMMIT8      first 8 hex chars of the submitted commit (for order tags)
  CT_API_URL   override API base (default https://api.predicted.gg)
  BTC_SPOT / ETH_SPOT   optional spot override if instruments carry none
"""

import json
import math
import os
import sys
import urllib.parse
import urllib.request
from datetime import datetime, timezone

API_BASE_DEFAULT = "https://api.predicted.gg"
UNDERLYINGS = ("BTC_USDC", "ETH_USDC")
OTM_TARGETS = (0.10, 0.15, 0.20)          # fraction out of the money
PREMIUM_FRACTION_PER_ORDER = 0.0125       # ~1.25% of equity per order
MAX_SPREAD_FRACTION = 0.05                # skip spreads > 5% of mid
# Deribit step/minimum sizes, in coins.
SIZE_RULES = {"BTC_USDC": (0.01, 0.01), "ETH_USDC": (0.1, 0.1)}


# --------------------------------------------------------------------------
# Pure helpers (no network, no globals mutated)
# --------------------------------------------------------------------------

def parse_symbol(symbol):
    """Parse 'BTC_USDC-29JAN27-50000-C' into a dict, or return None."""
    if not isinstance(symbol, str):
        return None
    parts = symbol.strip().split("-")
    if len(parts) != 4:
        return None
    underlying, expiry_text, strike_text, kind = parts
    if kind not in ("C", "P"):
        return None
    try:
        strike = float(strike_text)
        expiry = datetime.strptime(expiry_text, "%d%b%y").replace(
            hour=8, tzinfo=timezone.utc)
    except ValueError:
        return None
    if strike <= 0:
        return None
    return {
        "symbol": symbol.strip(),
        "underlying": underlying,
        "expiry": expiry,
        "strike": strike,
        "kind": kind,
    }


def mid_price(bid, ask):
    """Mid of a two-sided quote, or None if the quote is unusable."""
    try:
        bid = float(bid)
        ask = float(ask)
    except (TypeError, ValueError):
        return None
    if bid <= 0 or ask <= 0 or ask < bid:
        return None
    return (bid + ask) / 2.0


def spread_ok(bid, ask, max_fraction=MAX_SPREAD_FRACTION):
    """True when the spread is at most max_fraction of the mid."""
    mid = mid_price(bid, ask)
    if mid is None:
        return False
    return (float(ask) - float(bid)) <= max_fraction * mid


def longest_expiry_contracts(contracts):
    """Keep only contracts at the furthest expiry in the list."""
    if not contracts:
        return []
    furthest = max(c["expiry"] for c in contracts)
    return [c for c in contracts if c["expiry"] == furthest]


def pick_strikes(contracts, spot, kind, targets=OTM_TARGETS):
    """Pick the listed strike nearest each OTM target for one side.

    Calls target spot*(1+t); puts target spot*(1-t). Each listed strike
    is used at most once, closest target first, so the ladder stays
    spread out instead of collapsing onto one strike.
    """
    if spot is None or spot <= 0:
        return []
    pool = sorted({c["strike"]: c for c in contracts if c["kind"] == kind}.values(),
                  key=lambda c: c["strike"])
    chosen, used = [], set()
    for target in targets:
        wanted = spot * (1 + target) if kind == "C" else spot * (1 - target)
        best = None
        for contract in pool:
            if contract["strike"] in used:
                continue
            distance = abs(math.log(contract["strike"] / wanted))
            if best is None or distance < best[0]:
                best = (distance, contract)
        if best is not None:
            used.add(best[1]["strike"])
            chosen.append(best[1])
    return chosen


def size_for_budget(budget, premium, step, minimum):
    """Largest step-aligned size whose premium fits the budget.

    Returns 0.0 when even the minimum size costs more than the budget,
    so the caller skips that order instead of overspending.
    """
    if budget <= 0 or premium <= 0 or step <= 0:
        return 0.0
    steps = math.floor((budget / premium) / step + 1e-9)
    size = round(steps * step, 10)
    if size < minimum - 1e-12:
        return 0.0
    return size


def order_tag(commit8, n):
    """Repo-to-tape tag: mf1.<commit8>.<n>."""
    commit8 = (commit8 or "").strip().lower()
    if len(commit8) != 8 or any(ch not in "0123456789abcdef" for ch in commit8):
        raise ValueError("COMMIT8 must be the first 8 hex chars of the commit")
    if n < 1:
        raise ValueError("order counter starts at 1")
    return f"mf1.{commit8}.{n}"


def build_plan(instruments, quotes, spots, equity, commit8):
    """Build the 12-order ladder from instruments + quotes (pure).

    instruments: iterable of symbol strings (or dicts with 'symbol').
    quotes: {symbol: (bid, ask)}. spots: {underlying: spot price}.
    Returns a list of order dicts ready to POST, minus nothing.
    """
    if equity is None or equity <= 0:
        return []
    parsed = []
    for item in instruments:
        symbol = item.get("symbol") if isinstance(item, dict) else item
        contract = parse_symbol(symbol)
        if contract and contract["underlying"] in UNDERLYINGS:
            parsed.append(contract)

    orders = []
    counter = 0
    for underlying in UNDERLYINGS:
        mine = longest_expiry_contracts(
            [c for c in parsed if c["underlying"] == underlying])
        spot = spots.get(underlying)
        step, minimum = SIZE_RULES[underlying]
        budget = equity * PREMIUM_FRACTION_PER_ORDER
        for kind in ("C", "P"):
            for contract in pick_strikes(mine, spot, kind):
                quote = quotes.get(contract["symbol"])
                if not quote:
                    continue
                bid, ask = quote
                if not spread_ok(bid, ask):
                    continue
                # Buys pay the ask on predicted.gg; size off the ask so
                # the premium budget is never exceeded by the fill price.
                qty = size_for_budget(budget, float(ask), step, minimum)
                if qty <= 0:
                    continue
                counter += 1
                orders.append({
                    "symbol": contract["symbol"],
                    "asset_class": "option",
                    "side": "buy",
                    "type": "limit",
                    "qty": f"{qty:g}",
                    "limit_price": f"{float(ask):g}",
                    "time_in_force": "gtc",
                    "client_order_id": order_tag(commit8, counter),
                })
    return orders


# --------------------------------------------------------------------------
# Live client (only used when run as a script)
# --------------------------------------------------------------------------

class PredictedClient:
    def __init__(self, api_key, base_url=API_BASE_DEFAULT):
        self.api_key = api_key
        self.base_url = base_url.rstrip("/")

    def _request(self, method, path, payload=None):
        data = json.dumps(payload).encode() if payload is not None else None
        request = urllib.request.Request(
            self.base_url + path, data=data, method=method,
            headers={"Authorization": f"Bearer {self.api_key}",
                     "Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=30) as response:
            body = response.read().decode("utf-8", "replace")
        return json.loads(body) if body.strip() else {}

    def account_equity(self):
        account = self._request("GET", "/v1/account")
        for key in ("equity", "account_equity", "balance", "cash"):
            value = account.get(key) if isinstance(account, dict) else None
            if value is not None:
                return float(value)
        raise RuntimeError(f"no equity field in account response: {account!r}")

    def instruments(self, underlying):
        query = urllib.parse.urlencode(
            {"underlying": underlying, "asset_class": "option"})
        data = self._request("GET", f"/v1/instruments?{query}")
        if isinstance(data, dict):
            return data.get("instruments") or data.get("data") or []
        return data or []

    def place_order(self, order):
        return self._request("POST", "/v1/orders", order)


def _quote_from(item):
    """Pull (bid, ask) out of an instrument dict if it carries a quote."""
    if not isinstance(item, dict):
        return None
    bid = item.get("bid", item.get("best_bid"))
    ask = item.get("ask", item.get("best_ask"))
    if bid is None or ask is None:
        quote = item.get("quote") or {}
        bid, ask = quote.get("bid"), quote.get("ask")
    if bid is None or ask is None:
        return None
    return (float(bid), float(ask))


def _spot_from(items, underlying):
    env_value = os.environ.get(underlying.split("_")[0] + "_SPOT")
    if env_value:
        return float(env_value)
    for item in items:
        if isinstance(item, dict):
            for key in ("underlying_price", "index_price", "spot", "underlying"):
                value = item.get(key)
                if isinstance(value, (int, float)) and value > 0:
                    return float(value)
    return None


def run(dry_run=False):
    api_key = os.environ.get("CT_API_KEY", "")
    commit8 = os.environ.get("COMMIT8", "")
    if not dry_run and not api_key:
        print("CT_API_KEY is required for a live run", file=sys.stderr)
        return 2
    order_tag(commit8, 1)  # fail fast on a bad tag before any order

    client = PredictedClient(api_key, os.environ.get("CT_API_URL", API_BASE_DEFAULT))
    equity = float(os.environ.get("EQUITY_OVERRIDE", "0")) or client.account_equity()

    instruments, quotes, spots = [], {}, {}
    for underlying in UNDERLYINGS:
        items = client.instruments(underlying)
        instruments.extend(items)
        spots[underlying] = _spot_from(items, underlying)
        for item in items:
            quote = _quote_from(item)
            if quote and isinstance(item, dict) and item.get("symbol"):
                quotes[item["symbol"]] = quote
        if spots[underlying] is None:
            print(f"warning: no spot for {underlying}; set "
                  f"{underlying.split('_')[0]}_SPOT to include it")

    plan = build_plan(instruments, quotes, spots, equity, commit8)
    print(f"equity={equity:.2f} planned_orders={len(plan)} "
          f"premium_budget_each={equity * PREMIUM_FRACTION_PER_ORDER:.2f}")
    for order in plan:
        print(json.dumps(order, sort_keys=True))
        if not dry_run:
            print("  ->", json.dumps(client.place_order(order), sort_keys=True))
    if len(plan) < 10:
        print("warning: fewer than 10 orders planned; check quotes/spreads "
              "before relying on this run for the min-fills gate")
    return 0


if __name__ == "__main__":
    sys.exit(run(dry_run="--dry-run" in sys.argv[1:]))
