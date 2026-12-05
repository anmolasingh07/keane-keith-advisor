"""Narrator tests on the real engine output (runs `python -m engine` if out/facts.json is missing)."""
import subprocess
import sys
import unittest

from agent import narrator

ROOT = narrator.ROOT


def real_facts():
    if not (narrator.OUT / "facts.json").is_file():
        subprocess.run([sys.executable, "-m", "engine"], cwd=ROOT, check=True)
    return narrator.load_facts()


class NarratorTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.facts = real_facts()

    def test_briefing_explains_the_cash_fall_from_facts(self):
        paras = narrator.briefing(self.facts)
        text = " ".join(p["text"] for p in paras)
        self.assertIn(narrator.fmt(self.facts["cash_bridge.movement"]), text)
        self.assertIn("green coffee", text)
        self.assertEqual(narrator.validate(text, self.facts), [])
        for p in paras:
            for fid in p["facts"]:
                self.assertTrue(self.facts[fid]["sources"], fid)

    def test_cash_bridge_adds_up(self):
        f = {k: v["value"] for k, v in self.facts.items()}
        total = f["cash_bridge.total.receipts"] + f["cash_bridge.total.payments"] + f["cash_bridge.total.one-offs"]
        self.assertAlmostEqual(total, f["cash_bridge.movement"], places=2)

    def test_validator_rejects_invented_numbers(self):
        self.assertEqual(narrator.validate("Cash fell about £9,300.", self.facts), ["£9,300"])
        self.assertEqual(narrator.validate("Cash fell £9,299.09 by 30 Nov 2026.", self.facts), [])

    def test_answers_are_grounded(self):
        for q in ("Should I take the Steamline deal?", "Who owes me money?", "Why is the bank down?",
                  "What about VAT?", "What's the weather?"):
            r = narrator.answer(q, self.facts)
            self.assertEqual(narrator.validate(r["text"], self.facts), [], q)
        self.assertIn("scenario.steamline.lowest_balance", narrator.answer("take Steamline?", self.facts)["facts"])
        self.assertEqual(narrator.answer("What's the weather?", self.facts)["facts"], [])

    def test_llm_text_with_unknown_number_falls_back(self):
        original = narrator._claude
        narrator._claude = lambda *a: "Cash fell about £9,300, roughly 25% down."
        try:
            r = narrator.answer("why is cash down", self.facts)
        finally:
            narrator._claude = original
        self.assertEqual(r["source"], "template")
        self.assertTrue(r["rejected"])


if __name__ == "__main__":
    unittest.main()
