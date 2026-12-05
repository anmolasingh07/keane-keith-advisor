import csv
import json
import os
import unittest
from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from agent import ask, narrator, records
from agent.test_planner import FACTS, blocks, call, draft
from engine.base import load_close

DATA = Path(__file__).resolve().parents[1] / "data"


def till_qty(month, category):
    total = 0
    for path in sorted(DATA.glob("*/larkhall/till/items-*.csv")):
        with open(path, newline="") as f:
            for row in csv.DictReader(f):
                d, m, y = row["Date"].split("/")
                if f"{y}-{m}" == month and row["Category"] == category:
                    total += int(row["Qty"])
    return total


class RecordsTest(unittest.TestCase):
    def test_describe_data_lists_every_table_and_document_kind(self):
        names = {d["dataset"] for d in records.describe_data()["datasets"]}
        self.assertTrue({"bank", "till.items", "stripe.balance_change_from_activity", "sales-invoices",
                         "sales-invoices.lines", "bills", "bills.lines", "receipts", "sales", "costs", "tax"} <= names)
        till = records.describe_data("till.items")
        self.assertEqual(till["fields"]["qty"]["type"], "number")
        self.assertIn("Hot Drinks", till["fields"]["category"]["examples"])
        self.assertIn("error", records.describe_data("weather"))

    def test_coffees_sold_last_month_ties_to_the_till_export(self):
        ledger = {}
        r = records.query_records("till.items", "qty", "sum", "item", {"category": "Hot Drinks"}, "2026-11", ledger=ledger)
        self.assertEqual(r["total"]["value"], till_qty("2026-11", "Hot Drinks"))
        self.assertEqual(r["unit"], "items")
        self.assertEqual(sum(g["value"] for g in r["groups"]), r["total"]["value"])
        close = load_close("open")
        fact = ledger[r["total"]["id"]]
        self.assertEqual(fact["op"], "query_records.sum")
        self.assertTrue(fact["sources"] and all(ref in close.records for ref in fact["sources"]))
        self.assertEqual(narrator.validate(f"You sold {narrator.fmt(fact)}.", {fact["id"]: fact}), [])
        self.assertEqual(narrator.fmt(fact), f"{int(fact['value']):,} items")

    def test_prior_quarter_and_out_of_range_periods(self):
        june = records.query_records("till.items", "qty", "sum", filters={"category": "Hot Drinks"}, period="2026-06")
        self.assertEqual(june["total"]["value"], till_qty("2026-06", "Hot Drinks"))
        december = records.query_records("till.items", "qty", "sum", period="2026-12")
        self.assertIsNone(december["total"])
        self.assertIn("2026-11-28", december["cannot_establish"])

    def test_posted_sales_and_tax_match_the_query_tools(self):
        from agent import query
        sales = records.query_records("sales", "amount", "sum", "channel", period="2026-09/2026-11")
        self.assertEqual(sales["total"]["value"], query.query_sales()["total"]["value"])
        tax = records.query_records("tax", "amount", "sum", "type", period="2026-06/2026-08")
        self.assertEqual(tax["total"]["value"], query.query_tax(period="2026-06/2026-08")["total"]["value"])

    def test_document_lines_filters_and_currencies(self):
        kg = records.query_records("sales-invoices.lines", "qty", "sum", "description", {"unit": "=kg"}, "2026-11")
        self.assertEqual(kg["unit"], "kg")
        self.assertGreater(kg["total"]["value"], 0)
        self.assertIn("error", records.query_records("bills", "total", "sum"))
        usd = records.query_records("bills", "total", "sum", filters={"currency": "USD"})
        self.assertEqual(usd["unit"], "USD")
        big = records.query_records("bank", "debit_amount", "count", filters={"debit_amount": ">1000"})
        small = records.query_records("bank", "debit_amount", "count", filters={"debit_amount": ["<=1000"]})
        every = records.query_records("bank", "debit_amount", "count", filters={"debit_amount": ">=0"})
        self.assertEqual(big["total"]["value"] + small["total"]["value"], every["total"]["value"])
        self.assertIn("error", records.query_records("till.items", "item", "sum"))
        self.assertEqual(records.query_records("till.items", "item", "count_distinct", period="2026-11")["unit"], "count")

    def test_search_documents_quotes_sources(self):
        r = records.search_documents("Steamline supply January")
        self.assertTrue(any("steamline" in m["file"] for m in r["matches"]))
        self.assertTrue(all(m["source"] for m in r["matches"]))


class RecordsPlannerTest(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {"LLM_PROVIDER": "anthropic", "ANTHROPIC_API_KEY": "test-key"}, clear=True)
        env.start()
        self.addCleanup(env.stop)
        client = patch.object(ask.urllib.request, "urlopen")
        self.http = client.start()
        self.addCleanup(client.stop)

    def test_any_question_is_answered_from_records_via_describe_and_query(self):
        def respond(req, **kwargs):
            messages = json.loads(req.data)["messages"]
            if len(messages) == 1:
                return blocks(call("describe_data"))
            if len(messages) == 3:
                return blocks(call("query_records", dataset="till.items", measure="qty", op="sum",
                                   filters={"category": "Hot Drinks"}, period="2026-11"))
            result = json.loads(messages[-1]["content"][0]["content"])
            return draft("You sold {f1} hot drinks at the market last month.", [result["total"]["id"]])

        self.http.side_effect = respond
        r = ask.answer("How many coffees were sold last month?", facts=FACTS, flags=[])
        sent = json.loads(self.http.call_args_list[0].args[0].data)
        self.assertTrue({"describe_data", "query_records", "search_documents"} <= {t["name"] for t in sent["tools"]})
        self.assertIn("describe_data", sent["system"])
        self.assertEqual(r["source"], "claude")
        self.assertEqual(r["tool_calls"], 2)
        self.assertTrue(r["verified"])
        self.assertIn(f"{till_qty('2026-11', 'Hot Drinks'):,} items", r["answer"]["text"])


if __name__ == "__main__":
    unittest.main()
