import unittest
from decimal import Decimal

from engine.advice_flags import run
from engine.base import load_close


class AdviceFlagsTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.close = load_close()
        cls.facts, cls.flags = run(cls.close)
        cls.by = {f["id"]: f["value"] for f in cls.facts}

    def test_pressmark_overbilling(self):
        self.assertEqual(self.by["advice_flags.overbilled.PM-2026-1018"], Decimal("192.00"))
        self.assertEqual([k for k in self.by if "overbilled" in k], ["advice_flags.overbilled.PM-2026-1018"])

    def test_corner_cup_uninvoiced_estimate(self):
        self.assertEqual(self.by["advice_flags.uninvoiced.corner-cup-oct"], Decimal("1404.00"))

    def test_flags_ask_a_person_and_cite_records(self):
        for item in self.flags:
            self.assertRegex(item["detail"], r"(Fiona|Maya):")
            self.assertTrue(all(ref in self.close.records for ref in item["sources"]))


if __name__ == "__main__":
    unittest.main()
