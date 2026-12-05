import unittest
from decimal import Decimal

from engine.base import load_close
from engine.receivables import run


class ReceivablesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.close = load_close()
        cls.facts, cls.flags = run(cls.close)

    def test_overdue_invoices_from_bank(self):
        ids = {f["id"].split(".")[-1] for f in self.facts if f["id"].startswith("receivables.overdue.")}
        self.assertEqual(ids, {"LCR-1205", "LCR-1214", "LCR-1229", "LCR-1249"})
        total = next(f for f in self.facts if f["id"] == "receivables.overdue-total")
        self.assertEqual(total["value"], Decimal("5038.40"))

    def test_remittance_beats_spreadsheet(self):
        keys = {f["key"] for f in self.flags}
        self.assertIn("receivables.sheet-vs-bank.LCR-1224", keys)
        self.assertIn("receivables.sheet-vs-bank.LCR-1231", keys)

    def test_all_sources_are_records(self):
        for item in self.facts + self.flags:
            self.assertTrue(item["sources"])
            self.assertTrue(all(ref in self.close.records for ref in item["sources"]))


if __name__ == "__main__":
    unittest.main()
