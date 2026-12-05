import json
import subprocess
import sys
import unittest
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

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
