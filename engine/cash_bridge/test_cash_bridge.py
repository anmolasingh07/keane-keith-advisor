import unittest
from decimal import Decimal

from engine.base import load_close
from engine.cash_bridge import run


class CashBridgeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.close = load_close()
        cls.facts, cls.flags = run(cls.close)
        cls.by_id = {f["id"]: f for f in cls.facts}

    def test_ties_to_bank_to_the_penny(self):
        self.assertEqual(self.flags, [])
        self.assertEqual(self.by_id["cash_bridge.opening"]["value"], Decimal("30078.71"))
        self.assertEqual(self.by_id["cash_bridge.closing"]["value"], Decimal("20779.62"))
        self.assertEqual(self.by_id["cash_bridge.movement"]["value"], Decimal("-9299.09"))

    def test_key_groups_match_bank(self):
        v = lambda k: self.by_id[f"cash_bridge.{k}"]["value"]
        self.assertEqual(v("receipts.wholesale-cafes") + v("receipts.export"), Decimal("67105.93"))
        self.assertEqual(v("payments.green-coffee"), Decimal("-60940.93"))
        self.assertEqual(v("total.one-offs"), Decimal("-8132.17"))

    def test_former_catch_all_is_split_into_named_payments(self):
        expected = {
            "accountancy": "-1824.00",
            "bank-fees": "-25.50",
            "cash-withdrawals": "-300.00",
            "okonjo-transfer": "-400.00",
        }
        values = {key: self.by_id[f"cash_bridge.payments.{key}"]["value"] for key in expected}
        self.assertEqual(values, {key: Decimal(amount) for key, amount in expected.items()})
        self.assertEqual(sum(values.values()), Decimal("-2549.50"))

    def test_every_fact_cites_real_records(self):
        ids = [f["id"] for f in self.facts]
        self.assertEqual(len(ids), len(set(ids)))
        for f in self.facts:
            self.assertTrue(f["sources"], f["id"])
            self.assertTrue(all(ref in self.close.records for ref in f["sources"]), f["id"])


if __name__ == "__main__":
    unittest.main()
