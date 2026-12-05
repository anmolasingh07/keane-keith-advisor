import csv
import unittest
from decimal import Decimal

from engine.base import load_close
from engine.cash_bridge import build_bridge


class CashBridgeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.close = load_close("open")
        cls.bridge = build_bridge(cls.close)
        cls.facts = {fact["id"]: fact for fact in cls.bridge.facts}

    def value(self, period, key):
        return self.facts[f"cash_bridge:{period}:{key}"]["value"]

    def test_every_bank_row_and_month_balance_reconcile_to_the_statement(self):
        expected = {"2026-09": "28095.29", "2026-10": "24010.61", "2026-11": "20779.62"}
        prior = self.close.data / "worked-examples/larkhall/bank/2026-08.csv"
        with prior.open(newline="", encoding="utf-8-sig") as stream:
            running_balance = Decimal(list(csv.DictReader(stream))[-1]["Balance"])
        self.assertEqual(running_balance, Decimal("30078.71"))
        for period, expected_close in expected.items():
            with self.subTest(period=period):
                opening = running_balance
                self.assertEqual(self.value(period, "opening"), opening)
                classified = {
                    self.bridge.records[fact["sources"][0]][1]: fact["value"]
                    for fact in self.bridge.facts if fact["id"].startswith(f"cash_bridge:{period}:bank:")
                }
                path = self.close.root / "bank" / f"{period}.csv"
                with path.open(newline="", encoding="utf-8-sig") as stream:
                    for row_number, row in enumerate(csv.DictReader(stream), 2):
                        change = Decimal(row["Credit Amount"] or "0") - Decimal(row["Debit Amount"] or "0")
                        running_balance += change
                        self.assertEqual(running_balance, Decimal(row["Balance"]))
                        self.assertEqual(classified.pop(f"row {row_number}"), change)
                self.assertFalse(classified)
                self.assertEqual(self.value(period, "closing"), running_balance)
                self.assertEqual(running_balance, Decimal(expected_close))
                self.assertEqual(self.value(period, "bank_movement"), running_balance - opening)
                self.assertEqual(self.value(period, "bank_line_sum"), running_balance - opening)
                self.assertEqual(self.value(period, "bank_reconciliation"), 0)
        self.assertFalse(any(":balance:" in flag["key"] for flag in self.bridge.flags))
        self.assertEqual(sum(self.value(period, "bank_movement") for period in expected), Decimal("-9299.09"))

    def test_components_reconcile_without_an_unexplained_line(self):
        keys = ("operating_profit", "debtors", "settlement", "creditors", "vat_accrual", "vat_paid",
                "green_coffee", "fx", "transfer_fees", "card", "loan_interest", "loan_capital")
        for period, loan_capital, fx, vat_paid in (
            ("2026-09", "-492.59", "-98.65", "0"),
            ("2026-10", "-495.63", "-270.96", "-1532.17"),
            ("2026-11", "-498.70", "-402.92", "0"),
        ):
            with self.subTest(period=period):
                total = sum(self.value(period, key) for key in keys)
                for key in ("capital_spend", "market_float", "london_direct_card", "okonjo_transfer"):
                    if f"cash_bridge:{period}:{key}" in self.facts:
                        total += self.value(period, key)
                self.assertEqual(total, self.value(period, "bank_movement"))
                self.assertEqual(self.value(period, "loan_capital"), Decimal(loan_capital))
                self.assertEqual(self.value(period, "fx"), Decimal(fx))
                self.assertEqual(self.value(period, "vat_paid"), Decimal(vat_paid))
                self.assertEqual(self.value(period, "stock"), "Not quantified")
        self.assertEqual(self.value("2026-09", "capital_spend"), Decimal("-4000"))
        self.assertEqual(self.value("2026-11", "market_float"), Decimal("-300"))
        self.assertFalse(any(key.endswith(":unexplained") for key in self.facts))

    def test_october_review_lines_cite_their_bank_rows(self):
        flags = {flag["key"]: flag for flag in self.bridge.flags}
        for key, amount, row in (
            ("london_direct_card", "-84.00", "row 7"),
            ("okonjo_transfer", "-400.00", "row 38"),
        ):
            with self.subTest(key=key):
                identifier = f"cash_bridge:2026-10:{key}"
                fact = self.facts[identifier]
                bank_ref = fact["sources"][0]
                self.assertEqual(fact["value"], Decimal(amount))
                self.assertEqual(self.bridge.records[bank_ref][:2], ("clients/larkhall/bank/2026-10.csv", row))
                self.assertIn(bank_ref, flags[identifier]["sources"])
                self.assertIn("Fiona:", flags[identifier]["detail"])
        self.assertIn(self.close.notes["london-direct"], flags["cash_bridge:2026-10:london_direct_card"]["sources"])

    def test_every_fact_and_flag_resolves_to_evidence_without_mutating_shared_close(self):
        self.assertEqual(len(self.facts), len(self.bridge.facts))
        for row in self.bridge.facts + self.bridge.flags:
            self.assertTrue(row["sources"])
            for ref in row["sources"]:
                name, locator, _ = self.bridge.records[ref]
                self.assertTrue((self.close.data / name).is_file())
                self.assertTrue(locator)
        cap = self.facts["cash_bridge:2026-09:loan_capital"]
        loan_ref = next(ref for ref in cap["sources"] if "/loan/" in self.bridge.records[ref][0])
        self.assertNotIn(loan_ref, self.close.records)
        self.assertTrue(any("BCI-5512" in flag["title"] for flag in self.bridge.flags))
