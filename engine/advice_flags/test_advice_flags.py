import unittest
from pathlib import Path

from engine.advice_flags import build_flags
from engine.base import load_close


class AdviceFlagTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.close = load_close()
        cls.flags = {flag["key"].split(".", 1)[1]: flag for flag in build_flags(cls.close)}

    def evidence(self, flag):
        return {(Path(file).name, locator) for file, locator, _ in
                (self.close.records[ref] for ref in flag["sources"])}

    def test_vat_estimate_and_box_five(self):
        flag = self.flags["vat-estimate"]
        for figure in ("£2,132.20 reclaim", "£0.00 of market output VAT", "£1,182.38", "£1,324.62 reclaim"):
            self.assertIn(figure, flag["detail"])
        self.assertTrue({("Larkhall accounts 2026-27.xlsx", "VAT!A5"),
                         ("Larkhall accounts 2026-27.xlsx", "VAT!A9")} <= self.evidence(flag))
        self.assertTrue(all(ref in flag["sources"] for box in (1, 4) for row in self.close.entries[box]
                            for ref in row["refs"]))

    def test_stripe_cutoff_does_not_claim_bank_settlement(self):
        flag = self.flags["stripe-cutoff"]
        for item in ("£3,012.00", "£2,955.02", "27 Nov–30 Nov", "04 Dec 2026", "bank credit not confirmed"):
            self.assertIn(item, flag["detail"])
        self.assertEqual(len(flag["sources"]), 59)
        self.assertEqual({file for file, _ in self.evidence(flag)}, {"balance_change_from_activity_2026-11.csv"})

    def test_missing_invoice_cites_sequence_neighbours(self):
        flag = self.flags["missing-lcr-1247"]
        self.assertIn("Maya, what happened to LCR-1247?", flag["detail"])
        self.assertEqual(self.evidence(flag), {("LCR-1246.pdf", "page 1"), ("LCR-1248.pdf", "page 1")})

    def test_overdue_cafes_without_counting_the_combined_remittance_twice(self):
        expected = {
            "bramble-bean-coffee": ("Cafes!A7", {"LCR-1239": ("£18.00", "15 Nov 2026")}),
            "corner-cup": ("Cafes!A5", {"LCR-1205": ("£1,415.80", "08 Oct 2026"),
                                       "LCR-1214": ("£1,344.80", "22 Oct 2026")}),
            "little-fern": ("Cafes!A6", {"LCR-1229": ("£1,708.80", "05 Nov 2026")}),
            "peckham-rye-press": ("Cafes!A15", {"LCR-1249": ("£569.00", "28 Nov 2026")}),
        }
        self.assertEqual({key for key in self.flags if key.startswith("overdue-")},
                         {f"overdue-{key}" for key in expected})
        for cafe, (terms, balances) in expected.items():
            flag = self.flags[f"overdue-{cafe}"]
            self.assertIn("30-day workbook terms", flag["detail"])
            self.assertIn(("Larkhall accounts 2026-27.xlsx", terms), self.evidence(flag))
            for invoice, (amount, due) in balances.items():
                self.assertIn(f"{invoice}: {amount} unmatched, due {due}", flag["detail"])
                self.assertIn((f"{invoice}.pdf", "page 1"), self.evidence(flag))
        self.assertIn(("2026-11.csv", "row 26"), self.evidence(self.flags["overdue-bramble-bean-coffee"]))

    def test_contract_and_source_keys(self):
        for flag in self.flags.values():
            self.assertEqual(set(flag), {"key", "title", "detail", "sources", "priority", "decision"})
            self.assertEqual(flag["decision"], "pending")
            self.assertTrue(flag["sources"])
            self.assertTrue(all(ref in self.close.records for ref in flag["sources"]))
            self.assertEqual(flag["detail"].count("?"), 1)
            self.assertRegex(flag["detail"], r"(Fiona|Maya), .*\?$")
