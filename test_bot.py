"""Unit tests for bot.py pure helpers. Run: python3 -m unittest -v"""

import unittest

import bot


def ladder_symbols():
    symbols = []
    for strike in (60000, 70000, 80000, 90000, 100000, 110000, 120000, 130000):
        symbols.append(f"BTC_USDC-29JAN27-{strike}-C")
        symbols.append(f"BTC_USDC-29JAN27-{strike}-P")
    for strike in (1600, 2000, 2400, 2800, 3200, 3600, 4000):
        symbols.append(f"ETH_USDC-29JAN27-{strike}-C")
        symbols.append(f"ETH_USDC-29JAN27-{strike}-P")
    # A nearer expiry that must be ignored in favour of the longest.
    symbols.append("BTC_USDC-25DEC26-110000-C")
    symbols.append("ETH_USDC-25DEC26-3600-P")
    return symbols


class ParseSymbolTests(unittest.TestCase):
    def test_parses_deribit_symbol(self):
        contract = bot.parse_symbol("BTC_USDC-29JAN27-50000-C")
        self.assertEqual(contract["underlying"], "BTC_USDC")
        self.assertEqual(contract["strike"], 50000.0)
        self.assertEqual(contract["kind"], "C")
        self.assertEqual(contract["expiry"].year, 2027)

    def test_rejects_garbage(self):
        self.assertIsNone(bot.parse_symbol("BTC-USD"))
        self.assertIsNone(bot.parse_symbol("BTC_USDC-29JAN27-50000-X"))
        self.assertIsNone(bot.parse_symbol(None))


class SpreadTests(unittest.TestCase):
    def test_tight_spread_passes(self):
        self.assertTrue(bot.spread_ok(99.0, 101.0))       # 2% of mid

    def test_wide_spread_rejected(self):
        self.assertFalse(bot.spread_ok(90.0, 110.0))      # 20% of mid
        self.assertFalse(bot.spread_ok(0.0, 10.0))        # no bid
        self.assertFalse(bot.spread_ok(10.0, 9.0))        # crossed


class StrikePickTests(unittest.TestCase):
    def test_calls_sit_above_spot_puts_below(self):
        contracts = [bot.parse_symbol(s) for s in ladder_symbols()]
        btc = bot.longest_expiry_contracts(
            [c for c in contracts if c["underlying"] == "BTC_USDC"])
        calls = bot.pick_strikes(btc, spot=100000.0, kind="C")
        puts = bot.pick_strikes(btc, spot=100000.0, kind="P")
        # 10/15/20% OTM targets against the listed grid, no strike reused.
        self.assertEqual([c["strike"] for c in calls],
                         [110000.0, 120000.0, 130000.0])
        self.assertEqual([c["strike"] for c in puts],
                         [90000.0, 80000.0, 70000.0])
        self.assertEqual(len({c["strike"] for c in calls}), len(calls))
        self.assertEqual(len({c["strike"] for c in puts}), len(puts))

    def test_longest_expiry_wins(self):
        contracts = [bot.parse_symbol(s) for s in ladder_symbols()]
        btc = bot.longest_expiry_contracts(
            [c for c in contracts if c["underlying"] == "BTC_USDC"])
        self.assertTrue(all(c["expiry"].year == 2027 for c in btc))


class SizingTests(unittest.TestCase):
    def test_size_floors_to_step_within_budget(self):
        # $125 budget, $1000 premium, 0.01 step -> 0.12 BTC ($120).
        self.assertEqual(bot.size_for_budget(125.0, 1000.0, 0.01, 0.01), 0.12)

    def test_below_minimum_returns_zero(self):
        # Minimum 0.1 ETH at $2000 costs $200 > $125 budget.
        self.assertEqual(bot.size_for_budget(125.0, 2000.0, 0.1, 0.1), 0.0)
        self.assertEqual(bot.size_for_budget(0.0, 100.0, 0.01, 0.01), 0.0)


class TagTests(unittest.TestCase):
    def test_tag_format(self):
        self.assertEqual(bot.order_tag("a1b2c3d4", 7), "mf1.a1b2c3d4.7")

    def test_bad_commit_rejected(self):
        with self.assertRaises(ValueError):
            bot.order_tag("not-hex!", 1)
        with self.assertRaises(ValueError):
            bot.order_tag("a1b2c3d4", 0)


class PlanTests(unittest.TestCase):
    def test_plan_is_twelve_tagged_option_orders(self):
        symbols = ladder_symbols()
        quotes = {s: (98.0, 100.0) for s in symbols}  # ~2% spread
        spots = {"BTC_USDC": 100000.0, "ETH_USDC": 3000.0}
        plan = bot.build_plan(symbols, quotes, spots,
                              equity=10000.0, commit8="deadbeef")
        self.assertEqual(len(plan), 12)
        self.assertTrue(all(o["asset_class"] == "option" for o in plan))
        self.assertTrue(all(o["side"] == "buy" for o in plan))
        tags = [o["client_order_id"] for o in plan]
        self.assertEqual(tags, [f"mf1.deadbeef.{i}" for i in range(1, 13)])
        # Premium per order stays within ~1.25% of the $10k equity.
        for order in plan:
            premium = float(order["qty"]) * float(order["limit_price"])
            self.assertLessEqual(premium, 125.0 + 1e-9)

    def test_wide_spreads_are_skipped(self):
        symbols = ladder_symbols()
        quotes = {s: (50.0, 100.0) for s in symbols}  # 67% spread
        spots = {"BTC_USDC": 100000.0, "ETH_USDC": 3000.0}
        plan = bot.build_plan(symbols, quotes, spots,
                              equity=10000.0, commit8="deadbeef")
        self.assertEqual(plan, [])


if __name__ == "__main__":
    unittest.main()
