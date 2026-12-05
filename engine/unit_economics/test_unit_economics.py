import json
import unittest
from copy import copy
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

from close import day
from engine.base import load_close, write_outputs
from engine.unit_economics import build


D = Decimal


class UnitEconomicsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.close = load_close()
        cls.facts, cls.flags = build(cls.close)
        cls.by_key = {fact["id"].removeprefix("unit_economics."): fact for fact in cls.facts}
        cls.flags_by_key = {flag["key"].removeprefix("unit_economics."): flag for flag in cls.flags}

    def test_green_bills_and_hmrc_rates(self):
        green = self.by_key["green_coffee"]
        self.assertEqual(green["value"], D("7.34"))
        self.assertEqual(self.by_key["roasted_coffee"]["value"], D("8.64"))
        loss = self.by_key["roast_weight_loss"]
        self.assertEqual((loss["value"], loss["unit"]), (D(15), "%"))
        self.assertIn("not measured", loss["method"])
        sources = [self.close.records[ref] for ref in green["sources"]]
        self.assertEqual(sum("/bills/" in path for path, _, _ in sources), 9)
        self.assertEqual(sum("/exchange_rates/" in path for path, _, _ in sources), 3)
        guide = self.by_key["wholesale_guide"]
        self.assertEqual(guide["value"], "£19.50/kg")
        self.assertTrue(guide["method"].startswith("calc: r1.G "))
        cafe_rows = {ref: row for row, ref in self.close.workbook["Cafes"]}
        self.assertEqual(cafe_rows[guide["sources"][0]][6], guide["value"])

    def test_channel_contribution_at_the_same_price(self):
        expected = {
            "wholesale": ("0.18", "0.00", "10.68"),
            "stripe": ("0.26", "0.72", "9.88"),
            "market": ("0.37", "0.72", "9.77"),
        }
        for channel, values in expected.items():
            with self.subTest(channel=channel):
                for part, value in zip(("packaging", "fees", "margin"), values):
                    fact = self.by_key[f"{channel}.{part}"]
                    self.assertEqual(fact["value"], D(value))
                margin = self.by_key[f"{channel}.margin"]
                self.assertTrue(any("Pressmark_Price_List_2026_H2.pdf" in self.close.records[ref][0]
                                    for ref in margin["sources"]))
        self.assertIn("stripe.packaging_gap", self.flags_by_key)
        self.assertIn("two priced 250 g bags", self.by_key["stripe.packaging"]["method"])

    def test_wholesale_monthly_kg_uses_invoices_not_usual_cafe_volume(self):
        cafes = {row[0]: row[4] for row, _ in self.close.workbook["Cafes"] if type(row[4]) is int}
        self.assertEqual(sum(cafes.values()), 942)
        for month, kg in (("2026-09", 866), ("2026-10", 862), ("2026-11", 962)):
            with self.subTest(month=month):
                fact = self.by_key[f"wholesale.invoiced_kg.{month}"]
                self.assertEqual((fact["period"], fact["value"], fact["unit"]), (month, D(kg), "kg"))
                sources = [self.close.records[ref] for ref in fact["sources"]]
                invoice_refs = {(Path(file).stem, locator) for file, locator, _ in sources
                                if "/sales-invoices/" in file}
                expected = {(row[0], "page 1") for row, _ in self.close.workbook["Sales"]
                            if row[2] in cafes and day(row[1]).strftime("%Y-%m") == month}
                self.assertEqual(len(invoice_refs), 24)
                self.assertEqual(invoice_refs, expected)
                self.assertTrue(any(locator.startswith("Cafes!") for _, locator, _ in sources))

    def test_export_does_not_equate_shipped_and_roasted_weight(self):
        self.assertNotIn("export.margin", self.by_key)
        fees = self.by_key["export.fees_gross_proxy"]
        self.assertEqual((fees["value"], fees["unit"]), (D("0.04"), "GBP/gross kg"))
        self.assertEqual(self.by_key["export.margin_ceiling_estimate"]["value"], D("10.64"))
        gap = self.flags_by_key["export_net_weight_gap"]
        self.assertEqual(gap["decision"], "pending")
        self.assertIn("net roasted weight", gap["detail"])
        self.assertEqual(sum("/exports/" in self.close.records[ref][0] for ref in gap["sources"]), 3)

    def test_stripe_charge_without_description_only_excludes_that_charge(self):
        ident, (row, ref) = next((ident, item) for ident, item in self.close.activity.items()
                                if item[0]["reporting_category"] == "charge" and item[0]["fee"])
        close = copy(self.close)
        for replacement in ({k: v for k, v in row.items() if k != "description"},
                            {**row, "description": None}):
            with self.subTest(description=replacement.get("description", "(missing)")):
                close.activity = {**self.close.activity, ident: (replacement, ref)}
                facts, flags = build(close)
                facts = {fact["id"]: fact for fact in facts}
                gap = next(flag for flag in flags if flag["key"] == "unit_economics.stripe_weight_gap")
                self.assertIn(ref, gap["sources"])
                fees = facts["unit_economics.stripe.fees"]
                self.assertNotIn(ref, fees["sources"])
                original = self.by_key["stripe.fees"]
                self.assertEqual(set(fees["sources"]), set(original["sources"]) - {ref})
                self.assertEqual(facts["unit_economics.market.margin"], self.by_key["market.margin"])

    def test_stripe_dispute_fee_is_excluded_with_its_unweighed_charge(self):
        close = copy(self.close)
        charge_id = "txn_3TmLk010674"
        charge, charge_ref = close.activity[charge_id]
        _, dispute_ref = close.activity["txn_3TmLk010724"]
        payout_ref = next(ref for payout in close.payouts for row, ref in payout["rows"]
                          if row["balance_transaction_id"] == charge_id)
        close.activity = {**close.activity, charge_id: ({**charge, "description": None}, charge_ref)}

        facts, flags = build(close)
        fees = next(fact for fact in facts if fact["id"] == "unit_economics.stripe.fees")
        gap = next(flag for flag in flags if flag["key"] == "unit_economics.stripe_weight_gap")
        self.assertEqual(fees["value"], D("0.69"))
        self.assertEqual(set(fees["sources"]), set(self.by_key["stripe.fees"]["sources"])
                         - {charge_ref, dispute_ref})
        self.assertEqual(set(gap["sources"]), {charge_ref, payout_ref, dispute_ref})

    def test_stripe_retained_adjustment_cites_payout_order_evidence(self):
        close = copy(self.close)
        excluded_id = "txn_3TmLk010493"
        retained_id = "txn_3TmLk010674"
        excluded, excluded_ref = close.activity[excluded_id]
        retained, retained_ref = close.activity[retained_id]
        _, dispute_ref = close.activity["txn_3TmLk010724"]
        payout_ref = next(ref for payout in close.payouts for row, ref in payout["rows"]
                          if row["balance_transaction_id"] == retained_id)
        close.activity = {
            **close.activity,
            excluded_id: ({**excluded, "description": None}, excluded_ref),
            retained_id: ({**retained, "description": retained["description"].split(" - ", 1)[1]}, retained_ref),
        }
        close.payouts = [
            {**payout, "rows": [(row, ref) for row, ref in payout["rows"]
                                if row["balance_transaction_id"] != excluded_id]}
            for payout in close.payouts
        ]

        facts, flags = build(close)
        by_key = {fact["id"].removeprefix("unit_economics."): fact for fact in facts}
        for key in ("stripe.fees", "stripe.margin"):
            with self.subTest(key=key):
                self.assertIn(dispute_ref, by_key[key]["sources"])
                self.assertIn(payout_ref, by_key[key]["sources"])
        gap = next(flag for flag in flags if flag["key"] == "unit_economics.stripe_weight_gap")
        self.assertEqual(gap["sources"], [excluded_ref])

    def test_outputs_keep_resolving_pack_refs(self):
        for output in self.facts + self.flags:
            self.assertTrue(output["sources"])
            for ref in output["sources"]:
                path, locator, _ = self.close.records[ref]
                self.assertTrue((self.close.data / path).is_file())
                self.assertTrue(locator)
        with TemporaryDirectory() as directory:
            write_outputs(self.facts, self.flags, out=directory)
            out = Path(directory)
            self.assertEqual(json.loads((out / "facts.json").read_text(), parse_float=D), self.facts)
            self.assertEqual(json.loads((out / "flags.json").read_text()), self.flags)
