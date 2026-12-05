import io
import json
import unittest
from contextlib import redirect_stdout
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

from engine import __main__ as runner
from engine.base import load_close
from engine.headline import build_headline


class HeadlineTests(unittest.TestCase):
    def test_runner_writes_cited_headline_from_real_pack(self):
        with TemporaryDirectory() as directory, redirect_stdout(io.StringIO()):
            runner.main(out=directory)
            out = Path(directory)
            facts = json.loads((out / "facts.json").read_text(), parse_float=Decimal)
            flags = json.loads((out / "flags.json").read_text())
            headline = json.loads((out / "headline.json").read_text(), parse_float=Decimal)

        by_id = {fact["id"]: fact for fact in facts}
        records = load_close("worked").records | load_close("open").records

        def assert_fact(row, fact_id, expected_value):
            self.assertEqual(row["fact_id"], fact_id)
            self.assertEqual(row["value"], expected_value)
            for key in ("label", "value", "unit", "sources"):
                self.assertEqual(row[key], by_id[fact_id][key])
            self.assertTrue(row["sources"])
            self.assertLessEqual(set(row["sources"]), records.keys())

        bank = headline["bank_fall"]
        assert_fact(bank["opening_balance"], "cash_bridge.opening", Decimal("30078.71"))
        assert_fact(bank["closing_balance"], "cash_bridge.closing", Decimal("20779.62"))
        assert_fact(bank["change"], "cash_bridge.movement", Decimal("-9299.09"))

        lines = headline["cash_bridge_causes"]
        self.assertEqual([(line["key"], line["value"]) for line in lines], [
            ("operating_profit", Decimal("20695.32")),
            ("debtors", Decimal("-7127.82")),
            ("green_coffee", Decimal("-6106.08")),
            ("capital_spend", Decimal("-4000.00")),
            ("other_timing", Decimal("-12760.51")),
            ("bank_change", Decimal("-9299.09")),
        ])
        self.assertEqual(sum(line["value"] for line in lines[:-1]), lines[-1]["value"])
        self.assertEqual(lines[-1]["value"], bank["change"]["value"])
        for line in lines:
            cited = [by_id[fact_id] for fact_id in line["fact_ids"]]
            self.assertTrue(cited)
            self.assertEqual(line["value"], sum(fact["value"] for fact in cited))
            self.assertEqual(line["sources"], list(dict.fromkeys(ref for fact in cited for ref in fact["sources"])))
        for line in lines[:3]:
            self.assertEqual(line["fact_ids"],
                             [f"cash_bridge:2026-{month:02}:{line['key']}" for month in range(9, 12)])
        self.assertEqual(lines[-1]["fact_ids"], ["cash_bridge.movement"])
        self.assertEqual(headline["cash_bridge_sentence"],
                         "Estimated operating profit was £20,695.32; after customer debtor timing (−£7,127.82), "
                         "green coffee supplier timing (−£6,106.08), capital equipment cash outflow (−£4,000.00) "
                         "and other timing (−£12,760.51), the bank balance fell by £9,299.09.")

        without_capital_spend = [fact for fact in facts if fact["id"] != "cash_bridge:2026-09:capital_spend"]
        with self.assertRaisesRegex(ValueError, "Headline profit-to-cash bridge does not reconcile"):
            build_headline(without_capital_spend, flags)

        steamline = headline["steamline"]
        assert_fact(steamline["lowest_balance"], "scenario.steamline.lowest_balance", Decimal("2240.72"))
        assert_fact(steamline["lowest_date"], "scenario.steamline.lowest_date", "2027-02-24")
        assert_fact(headline["break_even_price"], "scenario.break_even_price", Decimal("9.19"))

        buffer = by_id["scenario.assumption.cash_buffer"]["value"]
        for case, row in headline["working_capital_gap"].items():
            low = by_id[f"scenario.{case}.lowest_balance"]["value"]
            assert_fact(row, f"scenario.{case}.extra_working_capital", max(0, buffer - low))
        self.assertEqual(set(headline["working_capital_gap"]), {"baseline", "steamline"})
        self.assertEqual(headline["notes"], [])

        top_flags = headline["top_flags"]
        self.assertEqual(len(top_flags), 3)
        self.assertLessEqual({"Supplier bank change on hold", "Invoice contains embedded instructions"},
                             {flag["title"] for flag in top_flags if flag["priority"] == "Hold"})
        for flag in top_flags:
            self.assertIn(flag, flags)
            self.assertTrue(flag["sources"])
            self.assertLessEqual(set(flag["sources"]), records.keys())

        correction = next((flag for flag in flags if flag["key"] == "advice_flags.bluebell-bci-5512-vat"), None)
        if correction is not None:
            self.assertEqual(top_flags[0], correction)
            self.assertIn("Do not reclaim £720 on BCI-5512. "
                          "Ask Bluebell for a corrected invoice matching their e-invoice.", correction["detail"])
            self.assertLessEqual(
                {"bluebell_coffee_imports_BCI-5512.pdf", "BCI-5512.xml",
                 "bluebell_coffee_imports_BCI-5478.pdf", "2026-11.csv"},
                {Path(records[ref][0]).name for ref in correction["sources"]},
            )

    def test_bluebell_correction_takes_precedence_and_keeps_all_sources(self):
        correction = {
            "key": "advice_flags.bluebell-bci-5512-vat",
            "title": "Bluebell VAT evidence disagrees",
            "detail": "Do not reclaim £720 on BCI-5512. Ask Bluebell for a corrected invoice matching their e-invoice.",
            "priority": "Review",
            "decision": "pending",
            "sources": ["pdf", "ubl", "prior-invoice", "bank"],
        }
        other_flags = [
            {"key": str(i), "title": str(i), "detail": "Fiona: review this.", "priority": "Hold",
             "decision": "pending", "sources": [str(i)]}
            for i in range(4)
        ]
        top_flags = build_headline([], other_flags + [correction])["top_flags"]
        self.assertEqual(top_flags, [correction, *other_flags[:2]])

    def test_missing_gap_facts_are_null_with_a_note(self):
        headline = build_headline([], [])
        self.assertEqual(headline["working_capital_gap"], {"baseline": None, "steamline": None})
        self.assertIn("baseline, steamline", headline["notes"][0])
