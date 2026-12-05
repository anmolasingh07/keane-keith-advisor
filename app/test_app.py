"""App tests: each demo screen renders from real facts, numbers open their source rows, Fiona gates Maya."""
import os
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from urllib.parse import quote
from unittest import mock

from agent import narrator
from agent.test_narrator import real_facts
from app import server


class AppTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.facts = real_facts()

    def test_briefing_links_every_number_to_its_sources(self):
        html = server.briefing_page({})
        self.assertIn(f'href="/fact?id=cash_bridge.movement"', html)
        self.assertIn(narrator.fmt(self.facts["cash_bridge.movement"]), html)

    def test_source_drawer_resolves_rows_and_original_file(self):
        fact = self.facts["cash_bridge.payments.green-coffee"]
        html = server.fact_page({"id": fact["id"]})
        recs = server.close().records
        ref = next(r for r in fact["sources"] if r in recs)
        self.assertIn(ref[:10], html)
        self.assertTrue((server.data_root() / recs[ref][0]).is_file())
        self.assertIn(recs[ref][0], server.source_page({"ref": ref}))

    def test_flags_go_to_fiona_first(self):
        rows = server.flags()
        titles = [f["title"] for f in rows[:3]]
        self.assertTrue(any("VAT estimate" in t for t in titles), titles)
        self.assertTrue(any("bank change" in t.lower() for t in titles), titles)
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            key = rows[0]["key"]
            self.assertEqual(server.status(key, out), "pending")
            server.decide(key, "accepted", out=out)
            self.assertEqual(server.status(key, out), "accepted")
            self.assertRaises(ValueError, server.decide, key, "paid", out=out)

    def test_maya_sees_only_accepted_flags(self):
        title = server.flags()[0]["title"]
        with mock.patch.object(server, "status", lambda key, out=None: "pending"):
            self.assertNotIn(title, server.briefing_page({}).split("Checked by Fiona")[1])
        with mock.patch.object(server, "status", lambda key, out=None: "accepted"):
            self.assertIn(server.esc(title), server.briefing_page({}).split("Checked by Fiona")[1])

    def test_simulation_reruns_the_engine(self):
        base = server.simulate_page({})
        worse = server.simulate_page({"kg": "2000", "days": "90", "price": "19.5"})
        self.assertIn(narrator.fmt(self.facts["scenario.steamline.lowest_balance"]), base)
        self.assertIn("overdrawn", worse)
        self.assertIn("Could not run", server.simulate_page({"kg": "-5"}))
        self.assertIn('href="/simulate"', base.split("</header>")[0])
        self.assertNotIn('href="/steamline"', base)

    def test_simulation_projects_each_volume(self):
        html = server.simulate_page({"kg": "1000", "days": "60", "price": "19.5"})
        table = html.split("<table class=voltab>", 1)[1].split("</table>", 1)[0]
        self.assertEqual(table.count("<tr"), 1 + 6)
        self.assertIn("1,000 kg</b> · current", table)
        self.assertIn(f"£{1000 * 19.5:,.0f}", table)
        most = server.max_volume_without_funding("19.5", "60")
        if most is not None:
            self.assertEqual(server._rerun(most, 19.5, 60)["need"], 0)
            self.assertIn(f"{most:,.0f} kg", html)
            if most < 3000:
                self.assertGreater(server._rerun(most + 50, 19.5, 60)["need"], 0)

    def test_advisor_chat_answers_in_the_current_scenario(self):
        self.assertIn("id=advisor", server.simulate_page({}))
        q = server.scenario_question("Should I take this order?", "1200", "18", "45")
        self.assertEqual(q, "Should I take this order? (Scenario: 1200 kg per month, at £18/kg, paid after 45 days.)")
        self.assertEqual(server.scenario_question("Can I sell 800 kg at £21/kg?", "1200", "18", "45"),
                         "Can I sell 800 kg at £21/kg? (Scenario: paid after 45 days.)")
        self.assertEqual(server.scenario_question("Which cafes owe me money?", "1200", "18", "45"), "Which cafes owe me money?")
        response = {"answer": {"text": "Yes on cash.", "facts": []}, "source": "rules"}
        with mock.patch.object(server.ask, "answer", return_value=response) as ask:
            html = server.advisor_reply({"q": "Should I take this order?", "kg": "1200", "price": "18", "days": "45", "ctx": "1"})
            ask.assert_called_once_with(q, "owner")
            self.assertIn('<div class="answer">', html)
            server.advisor_reply({"q": "Should I take this order?", "kg": "1200", "ctx": "0"})
            ask.assert_called_with("Should I take this order?", "owner")
        real = server.advisor_reply({"q": "Should I take this order?", "kg": "2000", "price": "19.5", "days": "90", "ctx": "1"})
        self.assertIn("overdrawn", real)

    def test_ask_renders_five_parts_and_linked_calculation(self):
        base = self.facts["cash_bridge.movement"]
        ref = next(r for r in base["sources"] if r in server.close().records)
        value = Decimal(str(base["value"]))
        total = {"id": "d2", "value": value * 2, "op": "sum", "unit": "GBP",
                 "input_ids": ["d1", base["id"]], "sources": [ref]}
        response = {
            "answer_template": "The combined amount is {f1}, compared with {f2}.",
            "figures": [total["id"], base["id"]],
            "assumptions": ["Using the reported period and {f2}."],
            "cannot_establish": ["Whether it will recur."],
            "fiona_question": "Can you verify {f1}?",
            "ledger": [
                {"id": "d1", "value": str(value), "op": "sum", "input_ids": [base["id"]], "sources": [ref]},
                {**total, "value": str(total["value"])},
            ],
            "label": "Answered by Gemini (gemini-2.5-flash), 2 tool calls, all figures verified",
        }
        for page, mode in ((server.briefing_page, "owner"), (server.fiona_page, "accountant")):
            with self.subTest(mode=mode), mock.patch.object(server.ask, "answer", return_value=response) as ask:
                html = page({"q": "What was the combined amount?"}).split('<div class="answer">', 1)[1]
                ask.assert_called_once_with("What was the combined amount?", mode)
                parts = ("Answer</div>", "How we know</div>", "Assumptions</div>",
                         "What the records can't establish</div>", "Question for Fiona</div>")
                self.assertEqual([html.index(part) for part in parts], sorted(html.index(part) for part in parts))
                self.assertNotIn("{f1}", html)
                self.assertNotIn("{f2}", html)
                self.assertIn(response["label"], html)
                self.assertIn(f'href="#ask-calculation-1" title="d2">{narrator.fmt(total)}</a>', html)
                self.assertIn(f'href="/fact?id={base["id"]}"', html)
                self.assertIn('id="ask-calculation-1"><h3>How we got this</h3>', html)
                self.assertIn('href="#ask-calculation-2"', html)
                self.assertIn('id="ask-calculation-2"', html)
                self.assertIn("Operation: sum", html)
                self.assertIn(f'href="/source?ref={quote(ref)}"', html)

    @mock.patch.dict(os.environ, clear=True)
    def test_ask_shows_unavailability_and_legacy_answers_remain_linked(self):
        response = {"answer_template": "No verified answer.", "label": "Gemini unavailable: <timeout>"}
        self.assertIn('class="check warn">Gemini unavailable: &lt;timeout&gt;', server.render_answer(response))
        base = self.facts["cash_bridge.movement"]
        response = {"answer": {"text": f"The bank fell {narrator.fmt(base)}.", "facts": [base["id"]]},
                    "facts": {base["id"]: base}, "source": "rules"}
        with mock.patch.object(server.ask, "answer", return_value=response):
            html = server.briefing_page({"q": "Why did my bank fall?"}).split('<div class="answer">', 1)[1]
        self.assertIn("Gemini unavailable:", html)
        self.assertIn('href="/fact?id=cash_bridge.movement"', html)

    def test_ask_box_error_names_the_configured_provider(self):
        for env, name in (({}, "Gemini"), ({"LLM_PROVIDER": "Anthropic"}, "Claude")):
            with self.subTest(name=name), mock.patch.dict(os.environ, env, clear=True):
                with mock.patch.object(server.ask, "answer", side_effect=RuntimeError):
                    html = server.ask_box("/", {"q": "Why did my bank fall?"}, "owner", server.QUESTIONS)
                self.assertIn(f'class="check warn">{name} unavailable:', html)

    def test_each_ask_box_has_four_clickable_suggestions(self):
        for page, path, question in ((server.briefing_page, "/", "What's my biggest driver of revenue?"),
                                     (server.fiona_page, "/fiona", "Can we reclaim the £720 on BCI-5512?")):
            with self.subTest(path=path):
                chips = page({}).split("<div class=chips>", 1)[1].split("</div>", 1)[0]
                self.assertEqual(chips.count(f'href="{path}?q='), 4)
                self.assertIn(f'href="{path}?q={quote(question)}#ask"', chips)


if __name__ == "__main__":
    unittest.main()
