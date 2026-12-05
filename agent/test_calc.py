import json
import unittest
from decimal import Decimal, ROUND_HALF_UP

from agent import ask, narrator
from agent.calc import calc
from agent.ledger import Ledger
from agent.test_narrator import real_facts


class CalcTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.facts = real_facts()

    def setUp(self):
        self.ledger = Ledger(self.facts)
        self.sep, self.oct, self.nov = [f"pnl.2026-{m}.revenue.wholesale" for m in ("09", "10", "11")]

    def test_arithmetic_and_record_provenance(self):
        ids = [self.sep, self.oct, self.nov]
        sep, oct_, nov = [Decimal(str(self.facts[i]["value"])) for i in ids]
        cases = [
            ("sum", ids, sep + oct_ + nov),
            ("difference", [self.sep, self.nov], sep - nov),
            ("ratio", [self.nov, self.sep], nov / sep),
            ("growth", [self.sep, self.nov], (nov - sep) / sep * 100),
            ("max", ids, max(sep, oct_, nov)),
            ("min", ids, min(sep, oct_, nov)),
            ("average", ids, (sep + oct_ + nov) / len(ids)),
        ]
        for op, inputs, expected in cases:
            with self.subTest(op=op):
                entry = calc(op, inputs, self.ledger)
                self.assertEqual(entry["op"], op)
                self.assertEqual(entry["input_ids"], inputs)
                self.assertEqual(entry["value"], expected.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
                self.assertEqual(entry["value"].as_tuple().exponent, -2)
                self.assertEqual(entry["sources"], list(dict.fromkeys(s for i in inputs for s in self.facts[i]["sources"])))

    def test_derived_inputs_rank_and_export(self):
        numerator = calc("sum", [self.sep, self.nov], self.ledger)
        totals = [f"pnl.2026-{m}.revenue.total" for m in ("09", "11")]
        denominator = calc("sum", totals, self.ledger)
        share = calc("share", [numerator["id"], denominator["id"]], self.ledger)
        expected = numerator["value"] / denominator["value"] * 100
        self.assertEqual(share["value"], expected.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))
        self.assertEqual(share["sources"], list(dict.fromkeys(numerator["sources"] + denominator["sources"])))
        ranked = calc("rank", [self.sep, self.nov, self.oct], self.ledger)
        self.assertEqual(ranked["value"], [self.nov, self.sep, self.oct])
        self.assertEqual(json.loads(json.dumps(self.ledger.to_list()))[2]["value"], str(share["value"]))

    def test_invalid_inputs_leave_ledger_unchanged(self):
        zero = calc("difference", [self.sep, self.sep], self.ledger)
        with self.assertRaisesRegex(ValueError, "zero denominator"):
            calc("ratio", [self.nov, zero["id"]], self.ledger)
        with self.assertRaises(KeyError):
            calc("sum", ["missing"], self.ledger)
        with self.assertRaises(ValueError):
            calc("difference", [self.sep], self.ledger)
        self.assertEqual(len(self.ledger.to_list()), 1)

    def test_only_the_current_question_accepts_its_calculation(self):
        entry = calc("difference", [self.sep, self.nov], self.ledger)
        stored_numbers = narrator.allowed_numbers(self.facts)
        while float(abs(entry["value"])) in stored_numbers:
            entry = calc("sum", [entry["id"], entry["id"]], self.ledger)
        parts = {"answer": ask._p("The change was {fact:" + entry["id"] + "}."),
                 "how_we_know": [], "assumptions": [], "cannot_establish": []}
        filled = ask._fill(parts, self.facts, self.ledger)
        self.assertEqual(filled["answer"]["facts"], [entry["id"]])
        self.assertIn(f"-£{abs(entry['value']):,.2f}", filled["answer"]["text"])
        self.assertEqual(ask._check(filled, self.facts, self.ledger), [])
        self.assertTrue(ask._check(filled, self.facts, Ledger(self.facts)))
        invalid = f"-£{abs(entry['value']) + Decimal('0.001'):,.3f}"
        self.assertEqual(narrator.validate(invalid, {}, self.ledger), [invalid])
