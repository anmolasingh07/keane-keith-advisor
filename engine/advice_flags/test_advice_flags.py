import json
import unittest
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

from engine import __main__ as runner
from engine.advice_flags import build, build_flags
from engine.base import load_close


class AdviceFlagTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.close = load_close()
        cls.facts, flags = build(cls.close)
        cls.flags = {flag["key"].split(".", 1)[1]: flag for flag in flags}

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

    def test_bluebell_flag_cites_the_disputed_box_four_entry_and_workbook(self):
        flag = self.flags["bluebell-bci-5512-vat"]
        self.assertEqual(flag["priority"], "Hold")
        self.assertIn("BCI-5512.xml shows zero-rated green coffee (category Z, 0% VAT)", flag["detail"])
        self.assertIn("£3,600.00", flag["detail"])
        self.assertIn("Fiona: Do not reclaim £720 on BCI-5512. "
                      "Ask Bluebell for a corrected invoice matching their e-invoice.", flag["detail"])
        self.assertIn("green coffee is zero-rated under VAT Notice 701/14", flag["detail"])
        self.assertEqual(self.evidence(flag), {
            ("bluebell_coffee_imports_BCI-5512.pdf", "page 1"), ("2026-11.csv", "row 11"),
            ("BCI-5512.xml", "whole file"),
            ("bluebell_coffee_imports_BCI-5478.pdf", "page 1"),
            ("Larkhall accounts 2026-27.xlsx", "Costs!A61"),
            ("Larkhall accounts 2026-27.xlsx", "Green coffee!A11"),
        })
        xml_ref = next(ref for ref in flag["sources"] if self.close.records[ref][0].endswith(".xml"))
        self.assertEqual(self.close.records[xml_ref][0], "clients/larkhall/bills/e-invoices/BCI-5512.xml")
        self.assertIn(flag, build_flags(self.close))

    def test_bluebell_corrected_box_four_cites_each_input_vat_document(self):
        fact, _ = self.facts
        self.assertEqual(fact["id"], "advice_flags.box4_excluding_bci_5512")
        self.assertEqual((fact["period"], fact["value"], fact["unit"]),
                         ("2026-09/2026-11", Decimal("3153.20"), "GBP"))
        self.assertEqual(fact["method"], "calc: sum(vat) - r1.vat")
        entries = self.close.entries[4]
        disputed = next(row for row in entries if row["label"] == "BCI-5512")
        self.assertEqual(fact["sources"][0], disputed["refs"][0])
        self.assertCountEqual(fact["sources"], [row["refs"][0] for row in entries])
        self.assertEqual(self.close.return_boxes[3], Decimal("3873.20"))

    def test_bluebell_corrected_box_five_reclaim_cites_output_vat(self):
        box_four, box_five = self.facts
        self.assertEqual(box_five["id"], "advice_flags.box5_excluding_bci_5512")
        self.assertIn("reclaim", box_five["label"])
        self.assertEqual((box_five["period"], box_five["value"], box_five["unit"]),
                         ("2026-09/2026-11", Decimal("604.62"), "GBP"))
        self.assertTrue(box_five["method"].startswith(f'calc: abs(fact("{box_four["id"]}") - (market_vat('))
        refs = list(box_four["sources"])
        for row in self.close.entries[1]:
            refs.extend(row["refs"] if row["label"].startswith("Saturday market · ") else row["refs"][:1])
        self.assertCountEqual(box_five["sources"], set(refs))
        self.assertEqual(self.close.return_boxes[4], Decimal("1324.62"))

    def test_engine_writes_bluebell_facts_and_flag(self):
        with TemporaryDirectory() as out:
            runner.main(out=out)
            facts = json.loads((Path(out) / "facts.json").read_text(), parse_float=Decimal)
            flags = json.loads((Path(out) / "flags.json").read_text())
        self.assertEqual({f["id"]: f["value"] for f in facts if f["id"].startswith("advice_flags.")}, {
            "advice_flags.box4_excluding_bci_5512": Decimal("3153.20"),
            "advice_flags.box5_excluding_bci_5512": Decimal("604.62"),
        })
        self.assertIn(self.flags["bluebell-bci-5512-vat"], flags)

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
            if flag["key"] == "advice_flags.bluebell-bci-5512-vat":
                continue
            self.assertEqual(flag["detail"].count("?"), 1)
            self.assertRegex(flag["detail"], r"(Fiona|Maya), .*\?$")
