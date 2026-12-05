import json
import subprocess
import sys
import unittest
from dataclasses import replace
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from shutil import copytree
from tempfile import TemporaryDirectory
from unittest.mock import patch

from engine.base import Fact, Flag, load_close, write_outputs

from . import AUDIT_PREFIX, _market, audit_facts
from .sources import RawSources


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

    def test_market_flags_another_days_deposit_even_when_amount_is_equal(self):
        entry = next(entry for entry in self.close.entries[6]
                     if entry["label"] == "Saturday market · 2026-09-05")
        other = next(ref for ref, (name, _, content) in self.close.records.items()
                     if "/bank/" in name and "01/09/2026" in content and "CASH DEPOSIT BRANCH MARKET" in content)
        refs = [*entry["refs"][:-1], other]
        args = ", ".join(f"r{i}" for i in range(1, len(refs) + 1))
        fact = Fact(id="test.wrong-cash", label=entry["label"], period="2026-09", value=entry["amount"],
                    unit="GBP", sources=refs, method=f"calc: market_net({args})")
        self.assertIn("cash deposit date does not match", audit_facts([fact])[0]["detail"])

    def test_market_accepts_tillpoint_without_location(self):
        entry = next(entry for entry in self.close.entries[6]
                     if entry["label"] == "Saturday market · 2026-09-05")
        raw = RawSources(self.close.data)
        *till, cash = [raw.read(*self.close.records[ref][:2]) for ref in entry["refs"]]
        without_location = [replace(row, fields={key: value for key, value in row.fields.items()
                                                if key != "location"}) for row in till]
        self.assertEqual(_market([*without_location, cash], "market_net"), entry["amount"])
        self.assertEqual(_market([till[0], *without_location[1:], cash], "market_net"), entry["amount"])
        another_export = replace(without_location[0], path=till[0].path.with_name("other-market.csv"))
        with self.assertRaisesRegex(ValueError, "cannot determine a single market"):
            _market([another_export, *without_location[1:], cash], "market_net")

    def test_market_matches_incoming_tillpoint_with_main_bank_and_cash_tin(self):
        raw = RawSources(self.close.data)
        entries = [entry for entry in self.close.entries[6] if entry["label"].startswith("Saturday market ·")]
        for suffix in (".csv", ".xlsx"):
            entry = next(entry for entry in entries if self.close.records[entry["refs"][-1]][0].endswith(suffix))
            *till, cash = [raw.read(*self.close.records[ref][:2]) for ref in entry["refs"]]
            incoming = replace(till[0], path=raw.root / "this-week/larkhall/inbox/exports" / till[0].path.name)
            self.assertEqual(_market([incoming, *till[1:], cash], "market_net"), entry["amount"])
            other = replace(cash, path=raw.root / "clients/another-client" / cash.path.parent.name / cash.path.name)
            with self.assertRaisesRegex(ValueError, "different market client"):
                _market([incoming, *till[1:], other], "market_net")

    def test_scenario_reads_email_invoice_fields_and_uses_verified_dependencies(self):
        def ref_for(suffix):
            return next(ref for ref, (name, _, _) in self.close.records.items() if name.endswith(suffix))

        offer_ref = ref_for("_fwd_steamline_supply.eml")
        terms = Fact(id="test.terms", label="Buyer payment terms", period="2026-12",
                     value=60, unit="days", sources=[offer_ref], method="calc: r1.offer_terms")
        volume = dict(terms, id="test.volume", value=1400, unit="kg/month", method="calc: r1.offer_kg")
        receipt = dict(terms, id="test.receipt", value="2027-03-12", unit="date",
                       sources=[offer_ref, "inputs"],
                       method='calc: add_days(next_annual(r1.offer_launch, date("2026-12-01")), fact("test.terms"))')
        green_ref = ref_for("meridian_green_coffee_MGC-2026-1116.pdf")
        green = dict(terms, id="test.green", value=Decimal("10"), unit="USD/kg",
                     sources=[green_ref], method="calc: r1.green_price")
        green_terms = dict(green, id="test.green-terms", value=30, unit="days",
                           method="calc: days_between(r1.due_date, r1.date)")
        bag = dict(green, id="test.bag", value=Decimal(".214"), unit="GBP/bag",
                   sources=[ref_for("pressmark_packaging_PM-2026-1018.pdf")],
                   method="calc: r1.bag_price / r1.bag_size")
        with TemporaryDirectory() as directory:
            data, records = self.literal_evidence(directory, {"start": "2026-12-01"})
            self.assertEqual(audit_facts([receipt, terms, volume, green, green_terms, bag], data=data, records=records), [])
            self.assertEqual(len(audit_facts([receipt, dict(terms, value=61)], data=data, records=records)), 2)

    def test_scenario_cash_minimum_first_date_gap_and_break_even(self):
        opening = self.balances[-1]
        flow = 'flow(date("2026-12-02"), -fact("test.bank.2026-11"))'
        expression = 'fact("test.bank.2026-11"), date("2026-12-01"), date("2026-12-03"), ' + flow
        low = dict(opening, id="test.low", method=f"calc: cash_min({expression})", value=0,
                   sources=[*opening["sources"], "inputs"])
        low_date = dict(low, id="test.low-date", method=f"calc: cash_min_date({expression})",
                        value="2026-12-02", unit="date")
        gap = dict(low, id="test.gap", method='calc: positive(-fact("test.low"))')
        break_even = dict(low, id="test.break-even", method='calc: ceil_penny(fact("test.low") / count())',
                          unit="GBP/kg")
        with TemporaryDirectory() as directory:
            data, records = self.literal_evidence(directory, {"start": "2026-12-01", "end": "2026-12-03",
                                                              "flow_date": "2026-12-02"})
            self.assertEqual(audit_facts([low_date, gap, break_even, low, opening], data=data, records=records), [])

    def literal_evidence(self, directory, inputs):
        data = Path(directory)
        for name in ("clients", "worked-examples", "reference", "this-week"):
            copytree(self.close.data / name, data / name)
        (data / "inputs.json").write_text(json.dumps(inputs), encoding="utf-8")
        records = data / "records.jsonl"
        records.write_text('{"id":"inputs","source":{"file":"inputs.json"}}\n', encoding="utf-8")
        return data, records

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

    def test_literals_require_matching_evidence_even_when_nested_and_aliases_are_flagged(self):
        base = self.balances[0]
        literal_date = dict(base, id="test.literal-date", value="2026-10-01", unit="date",
                            method='calc: date("2026-10-01")')
        literal_zero = dict(base, id="test.literal-zero", value=0, method="calc: zero()")
        nested_date = dict(literal_date, id="test.nested-date",
                           method='calc: iso_date(date("2026-10-01"))')
        nested_zero = dict(literal_zero, id="test.nested-zero", method="calc: abs(zero())")
        supported_date = dict(literal_date, id="test.supported-date", value="2026-09-30",
                              method='calc: date("2026-09-30")')
        supported_zero = dict(literal_zero, id="test.supported-zero", sources=["inputs"])
        filename, locator, _ = self.close.records[base["sources"][0]]
        repeated = dict(base, id="test.repeated", sources=[*base["sources"], "alias"],
                        method="calc: sum(bank_amount)", value=Decimal("-17"))
        with TemporaryDirectory() as directory:
            data, records = self.literal_evidence(directory, {"opening": 0})
            with records.open("a", encoding="utf-8") as stream:
                stream.write(json.dumps({"id": "alias", "source": {"file": f"data/{filename}",
                                                                   "row": int(locator.split()[-1])}}) + "\n")
            flags = audit_facts([literal_date, literal_zero, nested_date, nested_zero, supported_date,
                                 supported_zero, repeated], data=data, records=records)
        self.assertEqual(len(flags), 5)
        self.assertTrue(all("literal requires a matching cited field" in flag["detail"] for flag in flags[:4]))
        self.assertIn("cite the same location", flags[4]["detail"])

    def test_cash_bridge_recomputes_loan_vat_and_fee_in_statement_text(self):
        def bank_ref(month, description):
            return next(ref for ref, (name, _, text) in self.close.records.items()
                        if name.endswith(f"/bank/{month}.csv") and description in text)

        month = "2026-09"
        loan_file = "clients/larkhall/loan/Alderway_Loan_Schedule_ABF-2024-08192.pdf"
        loan_ref = sha256(f"{loan_file}:page 1".encode()).hexdigest()[:20]
        bank = bank_ref(month, "ALDERWAY BUSINESS FIN")
        loan = Fact(id="test.loan-interest", label="Loan interest paid", value=Decimal("-107.41"), unit="GBP",
                    period=month, sources=[bank, loan_ref], method='calc: loan_interest("2026-09", r1, r2)')
        principal = dict(loan, id="test.loan-capital", value=Decimal("-492.59"),
                         method='calc: loan_capital("2026-09", r1, r2)')
        fee = dict(loan, id="test.fx-fee", value=Decimal("-7"),
                   sources=[bank_ref(month, "LCR-1200 LESS 7.00 FEE")], method="calc: -r1.fx_fee")
        vat = dict(loan, id="test.vat", period="2026-10", value=Decimal("-1532.17"),
                   sources=[bank_ref("2026-10", "HMRC VAT")], method="bank.vat_paid")
        no_vat = dict(vat, id="test.no-vat", period=month, value=0, sources=[bank])
        self.assertEqual(audit_facts([loan, principal, fee, vat, no_vat]), [])

    def test_vat_paid_checks_file_level_bank_evidence(self):
        file = "clients/larkhall/bank/2026-09.csv"
        fact = dict(self.balances[0], id="test.vat-file", value=0, sources=["statement"], method="bank.vat_paid")
        with TemporaryDirectory() as directory:
            data = Path(directory)
            records = data / "records.jsonl"
            records.write_text(json.dumps({"id": "statement", "source": {"file": file}}) + "\n")
            self.assertEqual(audit_facts([fact], data=self.close.data, records=records), [])

            bank = data / file
            bank.parent.mkdir(parents=True)
            header = "Transaction Date,Transaction Description,Debit Amount,Credit Amount\n"
            for content, reason in (("", "no transaction rows"), (header, "no transaction rows"),
                                    (header + '01/09/2026,"open', "unexpected end of data"),
                                    (header + "01/09/2026,HMRC VAT\n", "malformed bank statement row")):
                with self.subTest(reason=reason, content=content):
                    bank.write_text(content)
                    flags = audit_facts([fact], data=data, records=records)
                    self.assertEqual(len(flags), 1)
                    self.assertIn(reason, flags[0]["detail"])
            bank.write_text(header + "01/09/2026,HMRC VAT,   ,   \n")
            self.assertEqual(audit_facts([fact], data=data, records=records), [])

    def test_unit_economics_reads_pressmark_and_order_weight_and_stripe_fee(self):
        path = "clients/larkhall/price-lists/Pressmark_Price_List_2026_H2.pdf"
        price_ref = sha256(f"{path}:page 1".encode()).hexdigest()[:20]
        price = Fact(id="test.bag-unit", label="Pressmark bag price", value=Decimal(".182"), unit="GBP/bag",
                     period="2026-09/2026-11", sources=[price_ref], method='calc: pressmark(r1, "PM-1KG-VLV")')
        activity = next((row, ref) for row, ref in self.close.activity.values()
                        if row["reporting_category"] == "charge" and "(1kg)" in (row.get("description") or "")
                        and row["currency"].lower() == "gbp")
        row, ref = activity
        fee = dict(price, id="test.stripe-fee", value=Decimal(row["fee"]), unit="GBP", sources=[ref],
                   method="calc: stripe_fees(r1)")
        weight = dict(price, id="test.bag-weight", value=1, unit="kg", sources=[ref],
                      method="calc: bag_kg(r1.description)")
        priced_order = dict(price, id="test.order-price", value=Decimal(".182"), sources=[ref, price_ref],
                            method="calc: bag_cost(r1.description, r2)")
        self.assertEqual(audit_facts([price, fee, weight, priced_order]), [])

    def test_long_weighted_order_expression_does_not_exhaust_python_stack(self):
        base = self.balances[0]
        fact = dict(base, id="test.many-terms", value=base["value"] * 700,
                    method="calc: " + " + ".join(["r1.balance"] * 700))
        self.assertEqual(audit_facts([fact]), [])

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
