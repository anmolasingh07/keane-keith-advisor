"""Runs agent/evals_rules.json through the ask agent (rule-based planner, no API key needed)."""
import json
import os
import unittest
from pathlib import Path
from unittest.mock import patch

from agent import ask, narrator
from agent.test_narrator import real_facts

EVALS = json.loads((Path(__file__).parent / "evals_rules.json").read_text())


def all_text(r):
    parts = [r["answer"], r["question_for_fiona"]] + r["how_we_know"] + r["assumptions"] + r["cannot_establish"]
    return " ".join(p["text"] for p in parts)


class AskEvals(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.facts = real_facts()

    def test_evals(self):
        for case in EVALS:
            with self.subTest(case["question"]):
                r = ask.answer(case["question"], case["mode"], use_llm=False)
                text = all_text(r)
                for part in ("answer", "how_we_know", "assumptions", "cannot_establish", "question_for_fiona"):
                    self.assertIn(part, r)
                self.assertTrue(r["answer"]["text"])
                self.assertTrue(r["question_for_fiona"]["text"])
                self.assertEqual(r["refused"], case["refused"])
                for fid in case["must_cite"]:
                    self.assertIn(fid, r["facts"])
                for s in case.get("must_contain", []):
                    self.assertIn(s, text)
                for s in case.get("must_not_contain", []):
                    self.assertNotIn(s, text)
                if case.get("cannot_establish"):
                    self.assertTrue(r["cannot_establish"])
                self.assertEqual(narrator.validate(text, {**self.facts, **r["facts"]}), [])
                for fid, f in r["facts"].items():
                    self.assertTrue(f["sources"], fid)

    @patch.dict(os.environ, {"LLM_PROVIDER": "anthropic"})
    def test_model_answer_with_unverified_number_is_rejected(self):
        original = ask._claude
        ask._claude = lambda *a: {"answer": {"text": "Cash fell about £9,300.", "facts": []}, "how_we_know": [],
                                  "assumptions": [], "cannot_establish": [], "question_for_fiona": {"text": "Ok?", "facts": []}}
        try:
            r = ask.answer("Why did my bank fall?", "owner")
        finally:
            ask._claude = original
        self.assertEqual(r["source"], "rules")
        self.assertIn("£9,300", r["rejected"])

    @patch.dict(os.environ, {"LLM_PROVIDER": "anthropic"})
    def test_model_placeholder_to_unknown_fact_is_rejected(self):
        original = ask._claude
        ask._claude = lambda *a: {"answer": {"text": "Profit was {fact:made.up}.", "facts": []}, "how_we_know": [],
                                  "assumptions": [], "cannot_establish": [], "question_for_fiona": {"text": "", "facts": []}}
        try:
            r = ask.answer("Why did my bank fall?", "owner")
        finally:
            ask._claude = original
        self.assertEqual(r["source"], "rules")
        self.assertTrue(r["rejected"])

    def test_tools_only_touch_engine_output(self):
        self.assertTrue(ask.search_facts(self.facts, "green coffee"))
        self.assertEqual(ask.get_fact(self.facts, "cash_bridge.movement")["value"], self.facts["cash_bridge.movement"]["value"])
        self.assertTrue(ask.search_flags(narrator.load_flags(), "bluebell bank"))
        w = ask.run_scenario(price_per_kg=15)
        self.assertEqual(w["whatif.scenario.assumption.price"]["value"], 15.0)


if __name__ == "__main__":
    unittest.main()
