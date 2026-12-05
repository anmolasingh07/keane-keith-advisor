import ast
import unittest
from copy import copy
from decimal import Decimal

from engine.base import load_close
from engine.receivables import build_receivables


class ReceivablesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.close = load_close("open")
        cls.records = dict(cls.close.records)
        cls.facts, cls.flags = build_receivables(cls.close)
        cls.by_id = {fact["id"]: fact for fact in cls.facts}

    def fact(self, cafe, metric):
        return self.by_id[f"receivables.{cafe}.2026-11-30.{metric}"]

    def test_cafe_balances_at_november_close(self):
        expected = {
            # Gross invoiced, applied receipts, outstanding, oldest open age, overdue.
            "corner_cup": ("6770.80", "1690.90", "5079.90", 83, "2760.60"),
            "little_fern": ("5043.80", "2471.00", "2572.80", 55, "1708.80"),
            "pilgrim_coffee_house": ("10907.20", "6997.90", "3909.30", 9, "0.00"),
            "bramble_bean_coffee": ("5127.60", "3789.20", "1338.40", 45, "18.00"),
            "peckham_rye_press": ("3378.70", "1350.80", "2027.90", 32, "569.00"),
        }
        metrics = ("invoiced", "received", "outstanding", "days-outstanding", "overdue")
        self.assertEqual(len(self.by_id), 14 * len(metrics))
        for cafe, values in expected.items():
            with self.subTest(cafe=cafe):
                self.assertEqual([self.fact(cafe, metric)["value"] for metric in metrics],
                                 [Decimal(value) if isinstance(value, str) else value for value in values])
        self.assertEqual({flag["title"]: flag["decision"] for flag in self.flags}, {
            "Corner Cup: overdue invoices": "pending",
            "Little Fern: overdue invoices": "pending",
            "Bramble & Bean Coffee: overdue invoices": "pending",
            "Peckham Rye Press: overdue invoices": "pending",
        })

    def test_shared_close_sources_are_resolvable_and_unchanged(self):
        self.assertEqual(self.close.records, self.records)
        for result in self.facts + self.flags:
            self.assertTrue(result["sources"])
            self.assertTrue(set(result["sources"]) <= self.records.keys())
        corner = self.fact("corner_cup", "overdue")
        refs = [self.records[key] for key in corner["sources"]]
        self.assertTrue(any(locator == "Cafes!A5" and "Corner Cup" in text for _, locator, text in refs))
        self.assertTrue(any(file.endswith("sales-invoices/LCR-1205.pdf") for file, _, _ in refs))
        pilgrim = self.fact("pilgrim_coffee_house", "received")
        remittances = [self.records[key] for key in pilgrim["sources"]
                       if "PILGRIM COFFEE HOUSE REMITTANCE" in self.records[key][2]]
        self.assertEqual(len(remittances), 1)
        self.assertTrue(remittances[0][0].endswith("bank/2026-11.csv"))

    def test_monetary_facts_have_calculation_methods(self):
        for fact in self.facts:
            if fact["unit"] == "GBP":
                with self.subTest(fact=fact["id"]):
                    self.assertTrue(fact["method"].startswith("calc: "))
                    ast.parse(fact["method"].removeprefix("calc: "), mode="eval")

    def test_days_outstanding_method_references_the_oldest_open_invoice(self):
        age_facts = [fact for fact in self.facts if fact["unit"] == "days"]
        self.assertEqual(len(age_facts), 14)
        for fact in age_facts:
            with self.subTest(fact=fact["id"]):
                self.assertRegex(fact["method"], r"^days: 2026-11-30 - r[1-9][0-9]*\.date$")
        corner = self.fact("corner_cup", "days-outstanding")
        self.assertEqual(corner["method"], "days: 2026-11-30 - r3.date")
        file, locator, _ = self.records[corner["sources"][2]]
        self.assertTrue(file.endswith("sales-invoices/LCR-1205.pdf"))
        self.assertEqual(locator, "page 1")

    def test_terms_come_from_workbook_and_due_today_is_not_overdue(self):
        close = copy(self.close)
        close.workbook = dict(self.close.workbook)
        close.workbook["Cafes"] = [
            (row[:3] + (83,) + row[4:] if row[0] == "Corner Cup" else row, ref)
            for row, ref in self.close.workbook["Cafes"]
        ]
        facts, flags = build_receivables(close)
        overdue = next(fact for fact in facts if fact["id"] == "receivables.corner_cup.2026-11-30.overdue")
        self.assertEqual(overdue["value"], Decimal("0.00"))
        self.assertNotIn("Corner Cup: overdue invoices", {flag["title"] for flag in flags})
