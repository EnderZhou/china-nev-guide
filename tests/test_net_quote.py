import unittest
from decimal import Decimal
from catalog_budget import invoice_price_ceiling

class NetQuoteTest(unittest.TestCase):
    def test_net_quote_with_deferred_subsidy_and_fees(self):
        net = Decimal("130000")
        deferred_subsidy = Decimal("8000")
        fees = Decimal("5000")
        before_subsidy = net + deferred_subsidy
        ceiling = invoice_price_ceiling(before_subsidy, fees, "half_2026_2027")
        self.assertEqual(ceiling, 127364)
        for price, expected in [(ceiling, True), (ceiling + 1, False)]:
            price = Decimal(price)
            tax = price / Decimal("1.13") * Decimal("0.05")
            self.assertEqual(price + tax + fees <= before_subsidy, expected)
