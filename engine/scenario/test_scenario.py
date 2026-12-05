import unittest
from decimal import Decimal

from engine.base import load_close
from engine.scenario import run, simulate


class ScenarioTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.close = load_close()
        cls.facts, cls.flags = run(cls.close)
        cls.by = {f["id"].split(".")[-1]: f["value"] for f in cls.facts}

    def test_inputs_from_pack(self):
        self.assertEqual(self.by["kg-per-month"], 1400)
        self.assertEqual(self.by["customer-terms"], 60)
        self.assertEqual(self.by["existing-book"], 942)
        self.assertEqual(self.by["price-guide"], Decimal("19.50"))
        self.assertAlmostEqual(float(self.by["green-cost"]), 7.34, places=2)

    def test_funding_rises_with_roast_loss_and_terms(self):
        self.assertGreater(self.by["peak-funding-loss-25"], self.by["peak-funding-loss-0"])
        base = simulate(19.5, 7.34, 0.15, 30, 60)["peak_funding"]
        self.assertGreater(simulate(19.5, 7.34, 0.15, 0, 60)["peak_funding"], base)
        self.assertLess(simulate(19.5, 7.34, 0.15, 30, 30)["peak_funding"], base)

    def test_unknowns_are_questions_and_sources_resolve(self):
        asks = [f for f in self.flags if "ask-" in f["key"]]
        self.assertEqual(len(asks), 5)
        for item in self.facts + self.flags:
            self.assertTrue(all(ref in self.close.records for ref in item["sources"]))


if __name__ == "__main__":
    unittest.main()
