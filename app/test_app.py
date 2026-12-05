"""App tests: each demo screen renders from real facts, numbers open their source rows, Fiona gates Maya."""
import tempfile
import unittest
from pathlib import Path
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
            self.assertNotIn(title, server.briefing_page({}).split("Signed off by Fiona")[1])
        with mock.patch.object(server, "status", lambda key, out=None: "accepted"):
            self.assertIn(server.esc(title), server.briefing_page({}).split("Signed off by Fiona")[1])

    def test_steamline_panel_reruns_the_engine(self):
        base = server.steamline_page({})
        worse = server.steamline_page({"kg": "2000", "days": "90", "price": "19.5"})
        self.assertIn(narrator.fmt(self.facts["scenario.steamline.lowest_balance"]), base)
        self.assertIn("run out of cash", worse)
        self.assertIn("Could not run", server.steamline_page({"kg": "-5"}))


if __name__ == "__main__":
    unittest.main()
