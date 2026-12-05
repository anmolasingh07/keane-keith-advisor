import csv
from decimal import Decimal
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from engine import __main__ as runner
from engine.base import load_close
from engine.pnl import build, run


class LarkhallPNLTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.close = load_close("open")
        facts, flags = build(cls.close)
        cls.facts = {fact["id"]: fact for fact in facts}
        cls.flags = {flag["key"]: flag for flag in flags}
        cls.records = load_close("worked", data=cls.close.data).records | cls.close.records
        cls.fact_count = len(facts)
        cls.flag_count = len(flags)

    def test_monthly_sales_exclude_vat_and_use_activity_dates(self):
        expected = {
            "2026-09": ("20568.00", "7788.00", "3627.07", "2951.16"),
            "2026-10": ("20023.00", "8170.00", "4558.30", "3046.97"),
            "2026-11": ("23302.00", "10468.00", "3653.05", "3135.26"),
        }
        for month, amounts in expected.items():
            with self.subTest(month=month):
                for channel, amount in zip(("wholesale", "stripe", "market", "export"), amounts):
                    self.assertEqual(self.facts[f"pnl.{month}.revenue.{channel}"]["value"], Decimal(amount))
                    direct = self.facts.get(f"pnl.{month}.direct_cost.{channel}")
                    self.assertEqual(self.facts[f"pnl.{month}.contribution.{channel}"]["value"],
                                     Decimal(amount) - (direct["value"] if direct else 0))
                self.assertEqual(self.facts[f"pnl.{month}.revenue.total"]["value"], sum(map(Decimal, amounts)))

        stripe = self.close.root / "stripe/balance_change_from_activity_2026-11.csv"
        with stripe.open(newline="") as source:
            activity = list(csv.DictReader(source))
        black_friday = [row for row in activity if "2026-11-27" <= row["created"][:10] <= "2026-11-30"
                        and row["reporting_category"] in {"charge", "refund"}]
        self.assertTrue(black_friday)
        source_rows = {
            self.close.records[ref][2] for ref in self.facts["pnl.2026-11.revenue.stripe"]["sources"]
        }
        self.assertTrue({row["balance_transaction_id"] for row in black_friday} <= {
            field.removeprefix("balance_transaction_id: ")
            for record in source_rows for field in record.split("  ·  ")
            if field.startswith("balance_transaction_id: ")
        })

    def test_monthly_costs_are_classified_and_missing_interest_is_not_zero(self):
        for month, green in {"2026-09": "17058.31", "2026-10": "22372.29", "2026-11": "13992.56"}.items():
            with self.subTest(month=month):
                prefix = f"pnl.{month}."
                self.assertEqual(self.facts[prefix + "cost.green_coffee"]["value"], Decimal(green))
                self.assertEqual(self.facts[prefix + "cost.payroll"]["value"], Decimal("4500"))
                self.assertEqual(self.facts[prefix + "cost.rent"]["value"], Decimal("2200"))
                self.assertGreater(self.facts[prefix + "cost.packaging"]["value"], 0)
                self.assertNotIn(prefix + "cost.loan_interest", self.facts)
                self.assertTrue(self.flags[prefix + "cost.loan_interest"]["sources"])
                recost = sum(self.facts[prefix + "cost." + kind]["value"] for kind in
                             ("green_coffee", "packaging", "payroll", "rent", "fx", "other"))
                self.assertEqual(self.facts[prefix + "cost.total"]["value"], recost)
                self.assertEqual(self.facts[prefix + "result"]["value"],
                                 self.facts[prefix + "revenue.total"]["value"] - recost)

        evidence = [self.records[ref][0] for ref in self.facts["pnl.2026-09.cost.total"]["sources"]]
        self.assertFalse(any("BE-4102" in file for file in evidence))
        self.assertIn("pnl.2026-09.depreciation", self.flags)
        self.assertIn("pnl.2026-10.bci-5512", self.flags)
        self.assertTrue(any(flag["title"] == "Cost document not posted" for flag in self.flags.values()))

    def test_bluebell_uses_the_supplier_invoice_and_flags_conflicting_tracker_vat(self):
        invoice = next(entry for entry in self.close.entries[7] if entry["label"] == "BCI-5512")
        invoice_ref = invoice["refs"][0]
        tracker, tracker_ref = next(
            (row, ref) for row, ref in self.close.workbook["Costs"]
            if row[2:4] == ("Green Coffee", "BCI-5512")
        )
        self.assertTrue(self.close.records[invoice_ref][0].endswith("/bluebell_coffee_imports_BCI-5512.pdf"))
        self.assertEqual(invoice["amount"], Decimal("3600.00"))
        invoice_vat = next(entry for entry in self.close.entries[4] if entry["label"] == "BCI-5512")
        self.assertEqual(invoice_vat["amount"], Decimal("720.00"))
        self.assertEqual(tracker[4], 720)

        fact = self.facts["pnl.2026-10.cost.green_coffee"]
        self.assertIn(invoice_ref, fact["sources"])
        self.assertNotIn(tracker_ref, fact["sources"])
        flag = self.flags["pnl.2026-10.bci-5512"]
        green_ref = next(ref for row, ref in self.close.workbook["Green coffee"] if row[2] == "BCI-5512")
        payment_ref = next(ref for _, label, amount, ref in self.close.bank
                           if "BCI-5512" in label and amount == Decimal("-3600.00"))
        self.assertLessEqual({invoice_ref, tracker_ref, green_ref, payment_ref}, set(flag["sources"]))
        self.assertIn("clients/larkhall/bills/e-invoices/BCI-5512.xml", flag["detail"])
        self.assertIn("Fiona:", flag["detail"])
        self.assertEqual(flag["detail"].count("?"), 1)

    def test_sources_resolve_to_close_records(self):
        self.assertEqual(len(self.facts), self.fact_count)
        self.assertEqual(len(self.flags), self.flag_count)
        for fact in self.facts.values():
            self.assertTrue(fact["sources"], fact["id"])
            self.assertLessEqual(set(fact["sources"]), self.records.keys(), fact["id"])
        for flag in self.flags.values():
            self.assertLessEqual(set(flag["sources"]), self.close.records.keys(), flag["key"])
        for month in ("2026-09", "2026-10", "2026-11"):
            export = self.facts[f"pnl.{month}.revenue.export"]
            files = [self.close.records[ref][0] for ref in export["sources"]]
            self.assertTrue(any("Dashline_Waybill" in path for path in files))
            self.assertTrue(any(path.endswith("/exchange_rates_summary.csv") for path in files))

    def test_realized_fx_is_booked_in_settlement_month_without_separate_fees(self):
        expected = {
            "2026-09": ("14.88", "6374.82", ("MGC-2026-0815", "ACT-2026-0818")),
            "2026-10": ("248.49", "162.72", ("MGC-2026-0915", "ACT-2026-0918")),
            "2026-11": ("371.32", "13466.09", ("MGC-2026-1014", "ACT-2026-1016")),
        }
        for month, (fx, result, invoices) in expected.items():
            with self.subTest(month=month):
                fact = self.facts[f"pnl.{month}.cost.fx"]
                self.assertEqual(fact["value"], Decimal(fx))
                self.assertEqual(self.facts[f"pnl.{month}.result"]["value"], Decimal(result))
                evidence = [self.records[ref] for ref in fact["sources"]]
                self.assertEqual(sum(file.endswith("exchange_rates_summary.csv") for file, _, _ in evidence), 1)
                bank = [text for file, _, text in evidence if file.endswith(f"/bank/{month}.csv")]
                self.assertEqual(len(bank), 2)
                for invoice in invoices:
                    self.assertTrue(any(file.endswith(f"{invoice}.pdf") for file, _, _ in evidence))
                    self.assertTrue(any(invoice in text for text in bank))

    def test_september_facts_explicitly_locate_worked_close_sources(self):
        worked = load_close("worked", data=self.close.data)
        opening_sources = set(self.facts["pnl.2026-09.cost.fx"]["sources"]) - self.close.records.keys()
        self.assertEqual({worked.records[ref][0].split("/")[-1] for ref in opening_sources}, {
            "altiplano_coffee_traders_ACT-2026-0818.pdf",
            "meridian_green_coffee_MGC-2026-0815.pdf",
        })
        for fact in self.facts.values():
            with self.subTest(fact=fact["id"]):
                non_open_refs = set(fact["sources"]) - self.close.records.keys()
                if non_open_refs:
                    self.assertEqual(non_open_refs, opening_sources)
                    self.assertIn("Close(data, 'worked')", fact["method"])
                    self.assertIn("Close(data, 'open')", fact["method"])
                else:
                    self.assertNotIn("Close(data, 'worked')", fact["method"])
        for name in ("cost.total", "result"):
            self.assertLessEqual(opening_sources, set(self.facts[f"pnl.2026-09.{name}"]["sources"]))

    def test_supplies_online_packaging_receipts_are_not_other_costs(self):
        expected = {
            "2026-09": ("1366.00", "3420.22", ("CD-0113",)),
            "2026-10": ("1882.00", "4432.77", ("CD-0119",)),
            "2026-11": ("1802.00", "4226.34", ("CD-0123", "CD-0127")),
        }
        for month, (packaging, other, receipts) in expected.items():
            with self.subTest(month=month):
                packaging_fact = self.facts[f"pnl.{month}.cost.packaging"]
                other_fact = self.facts[f"pnl.{month}.cost.other"]
                self.assertEqual(packaging_fact["value"], Decimal(packaging))
                self.assertEqual(other_fact["value"], Decimal(other))
                refs = {entry["refs"][0] for entry in self.close.entries[7] if entry["label"] in receipts}
                self.assertEqual(len(refs), len(receipts))
                self.assertLessEqual(refs, set(packaging_fact["sources"]))
                self.assertTrue(refs.isdisjoint(other_fact["sources"]))

    def test_recomputable_methods_use_their_cited_fields(self):
        prefix = "pnl.2026-09."
        for metric, field in {
            "revenue.wholesale": ".net",
            "revenue.stripe": ".gross",
            "revenue.export": ".usd_per_gbp",
            "cost.green_coffee": ".usd_per_gbp",
            "cost.payroll": ".C",
            "direct_cost.market": ".bank_amount",
        }.items():
            with self.subTest(metric=metric):
                method = self.facts[prefix + metric]["method"]
                self.assertTrue(method.startswith("calc: "), method)
                self.assertIn(field, method)

    def test_quarter_revenue_share_and_change_by_channel(self):
        months = ("2026-09", "2026-10", "2026-11")
        total = self.facts["pnl.quarter.revenue.total"]
        self.assertEqual(total["value"], Decimal("111290.81"))
        self.assertEqual(self.facts["pnl.quarter.revenue.wholesale"]["value"], Decimal("63893.00"))
        self.assertEqual(self.facts["pnl.quarter.share.wholesale"]["value"], Decimal("57.41"))
        for channel in ("wholesale", "stripe", "market", "export", "total"):
            with self.subTest(channel=channel):
                monthly = [self.facts[f"pnl.{month}.revenue.{channel}"] for month in months]
                quarter = self.facts[f"pnl.quarter.revenue.{channel}"]
                self.assertEqual(quarter["period"], "2026-09/2026-11")
                self.assertEqual(quarter["unit"], "GBP")
                self.assertEqual(quarter["value"], sum(fact["value"] for fact in monthly))
                self.assertEqual(set(quarter["sources"]), {ref for fact in monthly for ref in fact["sources"]})
                change = self.facts[f"pnl.quarter.change.{channel}"]
                self.assertEqual(change["value"], monthly[-1]["value"] - monthly[0]["value"])
                self.assertEqual(set(change["sources"]), set(monthly[0]["sources"]) | set(monthly[-1]["sources"]))
                growth = self.facts[f"pnl.quarter.growth.{channel}"]
                self.assertEqual(growth["unit"], "percent")
                self.assertEqual(growth["value"],
                                 (change["value"] / monthly[0]["value"] * 100).quantize(Decimal("0.01")))
        shares = [self.facts[f"pnl.quarter.share.{channel}"] for channel in ("wholesale", "stripe", "market", "export")]
        self.assertLessEqual(abs(sum(share["value"] for share in shares) - 100), Decimal("0.02"))
        for share in shares:
            self.assertEqual(set(share["sources"]), set(total["sources"]))
            self.assertTrue(share["method"].startswith("calc: pennies(fact("), share["method"])

    def test_engine_runner_discovers_pnl(self):
        self.assertIs(run, build)
        producers = tuple(producer for producer in runner.PRODUCERS if producer[0] == "pnl")
        with TemporaryDirectory() as directory, patch.object(runner, "PRODUCERS", producers):
            runner.main(out=directory)
            facts = json.loads((Path(directory) / "facts.json").read_text())
            flags = json.loads((Path(directory) / "flags.json").read_text())
        self.assertIn("pnl.2026-11.result", {fact["id"] for fact in facts})
        self.assertIn("pnl.2026-10.bci-5512", {flag["key"] for flag in flags})


if __name__ == "__main__":
    unittest.main()
