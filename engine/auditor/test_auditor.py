import json
import subprocess
import sys
import unittest
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from engine.base import Fact, Flag, load_close, write_outputs

from . import AUDIT_PREFIX, audit_facts


class AuditorTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.close = load_close()
        cls.balances = []
        for month, balance in (("2026-09", "28095.29"), ("2026-10", "24010.61"),
                               ("2026-11", "20779.62")):
            name = f"clients/larkhall/bank/{month}.csv"
            refs = [(int(locator.split()[1]), ref)
                    for ref, (file, locator, _) in cls.close.records.items() if file == name]
            cls.balances.append(Fact(id=f"test.bank.{month}", label="Month-end bank balance",
                                     period=month, value=Decimal(balance), unit="GBP",
                                     sources=[max(refs)[1]], method="bank.month_end_balance"))

    def test_real_pack_month_end_balances_and_one_penny_threshold(self):
        fact = self.balances[0]
        one_penny = dict(fact, id="test.one-penny", value=fact["value"] + Decimal(".01"))
        wrong = dict(fact, id="test.wrong", value=fact["value"] - Decimal(".02"))
        flags = audit_facts([*self.balances, one_penny, wrong])
        self.assertEqual(len(flags), 1)
        self.assertEqual(flags[0]["title"], "Fact did not audit: test.wrong")
        self.assertIn("28095.29", flags[0]["detail"])
        self.assertEqual(flags[0]["sources"], fact["sources"])

    def test_wrong_row_missing_ref_and_unknown_method_each_fail_closed(self):
        fact = self.balances[0]
        same_day_earlier = next(ref for ref, (file, _, content) in self.close.records.items()
                                if file.endswith("/bank/2026-09.csv") and "28103.79" in content)
        flags = audit_facts([
            dict(fact, id="test.wrong-row", sources=[same_day_earlier], value=Decimal("28103.79")),
            dict(fact, id="test.missing", sources=[*fact["sources"], "does-not-exist"]),
            dict(fact, id="test.incomplete", sources=[]),
            dict(fact, id="test.prose", method="I looked it up"),
            dict(fact, id="test.literal", method="calc: 28095.29"),
        ])
        self.assertEqual(len(flags), 5)
        for flag, reason in zip(flags, ("not the final bank row", "missing source ref",
                                       "missing or invalid source refs", "unsupported method", "unsupported calculation")):
            self.assertIn(reason, flag["detail"])

    def test_recomputes_export_with_real_pdf_and_hmrc_csv_sources(self):
        invoice = next(row for row in self.close.entries[6] if row["label"] == "LCR-1273")
        refs = sorted(invoice["refs"], key=lambda ref: not self.close.records[ref][0].endswith("/LCR-1273.pdf"))
        rate = next(ref for ref in refs if "exchange_rates_summary.csv" in self.close.records[ref][0])
        refs.remove(rate)
        refs.insert(1, rate)
        fact = Fact(id="test.export", label="Export in GBP", period="2026-11", unit="GBP",
                    value=invoice["amount"], sources=refs, method="calc: pennies(r1.net / r2.usd_per_gbp)")
        self.assertEqual(audit_facts([fact]), [])

    def test_cafe_invoice_age_is_exact(self):
        ref = next(ref for ref, (name, locator, _) in self.close.records.items()
                   if name.endswith("/sales-invoices/LCR-1273.pdf") and locator == "page 1")
        fact = Fact(id="test.age", label="Days from invoice", period="2026-11-30", value=4,
                    unit="days", sources=[ref], method="days: 2026-11-30 - r1.date")
        self.assertEqual(audit_facts([fact]), [])
        flags = audit_facts([dict(fact, value=5)])
        self.assertIn("reported 5, recomputed 4", flags[0]["detail"])

    def test_market_net_recomputes_cash_apportionment_and_one_sixth_vat(self):
        facts = []
        for index, entry in enumerate(self.close.entries[6]):
            if entry["label"].startswith("Saturday market ·"):
                args = ", ".join(f"r{i}" for i in range(1, len(entry["refs"]) + 1))
                facts.append(Fact(id=f"test.market.{index}", label=entry["label"], period="2026-09/2026-11",
                                  value=entry["amount"], unit="GBP", sources=entry["refs"],
                                  method=f"calc: market_net({args})"))
        self.assertTrue(facts)
        self.assertEqual(audit_facts(facts), [])

    def test_scenario_reads_email_invoice_fields_and_uses_verified_dependencies(self):
        def ref_for(suffix):
            return next(ref for ref, (name, _, _) in self.close.records.items() if name.endswith(suffix))

        offer_ref = ref_for("_fwd_steamline_supply.eml")
        terms = Fact(id="test.terms", label="Buyer payment terms", period="2026-12",
                     value=60, unit="days", sources=[offer_ref], method="calc: r1.offer_terms")
        volume = dict(terms, id="test.volume", value=1400, unit="kg/month", method="calc: r1.offer_kg")
        receipt = dict(terms, id="test.receipt", value="2027-03-12", unit="date",
                       method='calc: add_days(next_annual(r1.offer_launch, date("2026-12-01")), fact("test.terms"))')
        green_ref = ref_for("meridian_green_coffee_MGC-2026-1116.pdf")
        green = dict(terms, id="test.green", value=Decimal("10"), unit="USD/kg",
                     sources=[green_ref], method="calc: r1.green_price")
        green_terms = dict(green, id="test.green-terms", value=30, unit="days",
                           method="calc: days_between(r1.due_date, r1.date)")
        bag = dict(green, id="test.bag", value=Decimal(".214"), unit="GBP/bag",
                   sources=[ref_for("pressmark_packaging_PM-2026-1018.pdf")],
                   method="calc: r1.bag_price / r1.bag_size")
        self.assertEqual(audit_facts([receipt, terms, volume, green, green_terms, bag]), [])
        self.assertEqual(len(audit_facts([receipt, dict(terms, value=61)])), 2)

    def test_scenario_cash_minimum_first_date_gap_and_break_even(self):
        opening = self.balances[-1]
        flow = 'flow(date("2026-12-02"), -fact("test.bank.2026-11"))'
        expression = 'fact("test.bank.2026-11"), date("2026-12-01"), date("2026-12-03"), ' + flow
        low = dict(opening, id="test.low", method=f"calc: cash_min({expression})", value=0)
        low_date = dict(low, id="test.low-date", method=f"calc: cash_min_date({expression})",
                        value="2026-12-02", unit="date")
        gap = dict(low, id="test.gap", method='calc: positive(-fact("test.low"))')
        break_even = dict(low, id="test.break-even", method='calc: ceil_penny(fact("test.low") / count())',
                          unit="GBP/kg")
        self.assertEqual(audit_facts([low_date, gap, break_even, low, opening]), [])

    def test_readable_ingest_sources_survive_close_failure_and_check_assumptions_exactly(self):
        with TemporaryDirectory() as directory:
            data = Path(directory)
            (data / "inputs.json").write_text('{"price_per_kg": 19.50}', encoding="utf-8")
            (data / "activity.csv").write_text("Created\n2026-11-30T23:09:31Z\n", encoding="utf-8")
            records = data / "records.jsonl"
            records.write_text('{"id":"inputs","source":{"file":"inputs.json"}}\n'
                               '{"id":"activity","source":{"file":"activity.csv","row":2}}\n', encoding="utf-8")
            assumption = Fact(id="test.input", label="Declared quote", period="2026-12", value=Decimal("19.50"),
                              unit="GBP", sources=["inputs"], method="assumption: r1.price_per_kg")
            stamp = dict(assumption, id="test.timestamp", value="2026-11-30", unit="date", sources=["activity"],
                         method="calc: iso_date(r1.created)")
            with patch("engine.auditor.load_close", side_effect=FileNotFoundError("pack folder missing")):
                flags = audit_facts([self.balances[0], assumption, stamp, dict(assumption, value=Decimal("19.51"))],
                                    data=data, records=records)
            self.assertEqual(len(flags), 2)
            self.assertIn("Close source index unavailable", flags[0]["detail"])
            self.assertIn("pack folder missing", flags[0]["detail"])
            self.assertIn("19.51", flags[1]["detail"])

    def test_reopens_real_workbook_and_ingest_record_sources(self):
        market, ref = next((row, ref) for row, ref in self.close.workbook["Market"]
                           if isinstance(row[2], (float, int)))
        workbook_fact = Fact(id="test.cash-tin", label="Cash tin", period="2026-09",
                             value=market[2], unit="GBP", sources=[ref], method="calc: r1.C")
        path = self.close.data / "starter/data/bank_lines.jsonl"
        with path.open(encoding="utf-8") as file:
            row = json.loads(next(file))
        ingest_fact = Fact(id="test.ingest-amount", label="Bank amount", period="2026-06",
                           value=row["amount"], unit="GBP", sources=[row["id"]], method="calc: sum(bank_amount)")
        row.update(amount=0, amount_gbp=0)
        with TemporaryDirectory() as directory:
            records = Path(directory) / "records.jsonl"
            records.write_text(json.dumps(row) + "\n", encoding="utf-8")
            self.assertEqual(audit_facts([workbook_fact, ingest_fact], records=records), [])

    def test_cli_uses_stub_fallback_and_does_not_replace_facts_or_other_flags(self):
        wrong = dict(self.balances[0], value=0)
        existing = Flag(key="other", title="Other finding", detail="Other evidence",
                        sources=wrong["sources"], priority="Review", decision="pending")
        with TemporaryDirectory() as directory:
            out = Path(directory)
            write_outputs([wrong], [existing], out=out)
            stub = out / "stubs"
            stub.mkdir()
            (out / "facts.json").rename(stub / "facts.json")
            command = [sys.executable, "-m", "engine.auditor", "--out", str(out)]
            result = subprocess.run(command, capture_output=True, text=True)
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertIn("Audited 1 fact(s): 1 flagged.", result.stdout)
            flags = json.loads((out / "flags.json").read_text(encoding="utf-8"))
            self.assertEqual(flags[0], existing)
            self.assertTrue(flags[1]["key"].startswith(AUDIT_PREFIX))
            self.assertEqual(json.loads((stub / "facts.json").read_text(encoding="utf-8")), [wrong])
            self.assertFalse((out / "facts.json").exists())
            (out / "facts.json").write_text("[]", encoding="utf-8")
            result = subprocess.run(command, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads((out / "flags.json").read_text(encoding="utf-8")), [existing])
