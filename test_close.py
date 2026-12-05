import csv
import json
import re
import shutil
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from app import Handler, Workspace, payout_detail
from close import Close, D, boxes


DATA = Path(__file__).resolve().parent / "data"


class ReconciliationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.worked = Close(DATA, "worked")
        cls.draft = Close(DATA, "open")

    def test_worked_vat_return_and_raw_output(self):
        keys = ("vatDueSales", "vatDueAcquisitions", "totalVatDue", "vatReclaimedCurrPeriod", "netVatDue",
                "totalValueSalesExVAT", "totalValuePurchasesExVAT", "totalValueGoodsSuppliedExVAT",
                "totalAcquisitionsExVAT")
        report = json.loads((DATA / "firm/hmrc-api/vat-return-26A2-larkhall.json").read_text(), parse_float=D)
        expected = [report[key] for key in keys]
        self.assertEqual(boxes(self.worked.control_entries), expected)
        for box in (1, 2, 3, 6, 8, 9):
            self.assertEqual(self.worked.return_boxes[box - 1], expected[box - 1])
        self.assertEqual(self.worked.return_boxes[3] - expected[3], D("-249.27"))

    def test_worked_payout_provenance_and_quarter_boundary(self):
        payout = next(item for item in self.worked.payouts if item["id"] == "po_1TmLk20260703a")
        self.assertEqual([payout[k] for k in ("sales", "refunds", "fees", "net")],
                         [D("1920"), D("-45"), D("36.40"), D("1838.60")])
        bank = self.worked.records[payout["bank"]]
        self.assertTrue(bank[0].endswith("bank/2026-07.csv"))
        self.assertIn("1838.60", bank[2])
        self.assertEqual(len(payout["rows"]), 39)
        self.assertEqual(self.worked.records[payout["rows"][0][1]][1], "row 2")
        market = next(row for row in self.worked.entries[1] if "2026-08-29" in row["label"])
        self.assertTrue(self.worked.records[market["refs"][-1]][0].endswith("bank/2026-09.csv"))

    def test_open_return_and_provenance(self):
        self.assertEqual(self.draft.return_boxes, list(map(D, (
            "2548.58", "0", "2548.58", "3873.20", "1324.62", "111290", "80484", "0", "0"
        ))))
        self.assertEqual(len(self.draft.payouts), 13)
        self.assertTrue(all(item["bank"] for item in self.draft.payouts))
        for box in (1, 4, 6, 7):
            self.assertTrue(all(row["refs"] and all(ref in self.draft.records for ref in row["refs"])
                                for row in self.draft.entries[box]))
        self.assertIn("Supplier bank change on hold", {row["title"] for row in self.draft.issues.values()})

    def test_this_week_intake_and_unmatched_payout(self):
        with TemporaryDirectory() as tmp:
            data = Path(tmp) / "data"
            shutil.copytree(DATA, data)
            week = data / "this-week/larkhall"
            with (week / "new layout.csv").open("w") as output:
                output.write("Mystery,Column\n123,456\n")
            (week / "unreadable.txt").write_bytes(b"\xff\xfe")
            with (week / "merchant December.csv").open("w", newline="") as output:
                writer = csv.writer(output)
                writer.writerow(("Automatic Payout ID", "Automatic Payout Effective At", "Balance Transaction Id",
                                 "Created", "Currency", "Description", "Fee", "Gross", "Net", "Reporting Category"))
                writer.writerow(("po_test", "2026-12-04", "tx_test", "2026-11-30", "GBP", "Coffee", "1", "42", "41", "charge"))
                writer.writerow(("po_test", "2026-12-04", "tx_short", "2026-11-30"))
            result = Close(data, "open")
            payout = next(p for p in result.payouts if p["id"] == "po_test")
            self.assertIsNone(payout["bank"])
            self.assertEqual(payout["net"], D("41"))
            titles = {item["title"] for item in result.issues.values()}
            self.assertTrue({"Unknown CSV layout", "Unmatched Stripe payout", "Unparsed attachment"} <= titles)
            unreadable = next(item for item in result.issues.values() if item["title"] == "Unreadable incoming file")
            self.assertIn((unreadable["refs"][0], "Unreadable"), result.intake)
            self.assertTrue(result.records[unreadable["refs"][0]][0].endswith("unreadable.txt"))
            missing = next(item for item in result.issues.values()
                           if item["title"] == "Payout rows missing from Stripe activity" and "po_test:" in item["detail"])
            self.assertEqual(missing["refs"], [payout["rows"][0][1]])
            self.assertEqual(result.return_boxes[5:7], self.draft.return_boxes[5:7])
            truncated = next(item for item in result.issues.values() if item["title"] == "Truncated Stripe payout row")
            self.assertEqual(result.records[truncated["refs"][0]][1], "row 3")
            cash = next(item for item in result.issues.values() if item["title"] == "Market cash withdrawal")
            self.assertIn("stall change float", cash["detail"])
            self.assertTrue(any("transcripts/" in result.records[ref][0] for ref in cash["refs"]))

    def test_review_persists_and_only_explicit_acceptance_posts_invoice(self):
        with TemporaryDirectory() as tmp:
            db = Path(tmp) / "reviews.sqlite3"
            workspace = Workspace(DATA, db)
            workspace.cache["open"] = self.draft
            issue = next(i for i in self.draft.issues.values() if "embedded instructions" in i["title"])
            self.assertEqual(issue["decision"], "pending")
            self.assertTrue(workspace.decide("open", issue["key"], "accepted"))
            accepted = Workspace(DATA, db).get("open")
            self.assertEqual(accepted.issues[issue["key"]]["decision"], "accepted")
            self.assertEqual(accepted.return_boxes[3], self.draft.return_boxes[3] + D("53"))
            self.assertEqual(accepted.return_boxes[6], self.draft.return_boxes[6] + D("265"))
            self.assertTrue(workspace.decide("open", issue["key"], "rejected"))
            self.assertEqual(Workspace(DATA, db).get("open").return_boxes, self.draft.return_boxes)

    def test_truncated_duplicates_do_not_block_complete_payout(self):
        with TemporaryDirectory() as tmp:
            data = Path(tmp) / "data"
            shutil.copytree(DATA, data)
            stripe = data / "clients/larkhall/stripe"
            with (stripe / "payout_reconciliation_2026-09.csv").open(newline="") as source:
                reader = csv.reader(source)
                header, row = next(reader), next(reader)
            for path in (stripe / "00-short.csv", data / "this-week/larkhall/short.csv"):
                with path.open("w", newline="") as output:
                    csv.writer(output).writerows((header, row[:5]))

            result = Close(data, "open")
            payout = next(p for p in result.payouts if p["id"] == row[header.index("automatic_payout_id")])
            original = next(p for p in self.draft.payouts if p["id"] == payout["id"])
            self.assertIsNotNone(payout["bank"])
            self.assertEqual(payout["bank"], original["bank"])
            self.assertEqual(payout["rows"], original["rows"])
            self.assertNotIn("Truncated Stripe payout row", {item["title"] for item in result.issues.values()})
            self.assertNotIn("Conflicting truncated Stripe payout row", {item["title"] for item in result.issues.values()})

    def test_conflicting_truncated_stripe_row_blocks_payout_match(self):
        with TemporaryDirectory() as tmp:
            data = Path(tmp) / "data"
            shutil.copytree(DATA, data)
            stripe = data / "clients/larkhall/stripe/payout_reconciliation_2026-09.csv"
            with stripe.open(newline="") as source:
                reader = csv.reader(source)
                header, row = next(reader), next(reader)
            row[header.index("gross")] = "51.00"
            with (data / "this-week/larkhall/conflict.csv").open("w", newline="") as output:
                csv.writer(output).writerows((header, row[:header.index("gross") + 1]))

            result = Close(data, "open")
            payout = next(p for p in result.payouts if p["id"] == row[header.index("automatic_payout_id")])
            self.assertIsNone(payout["bank"])
            conflict = next(item for item in result.issues.values()
                            if item["title"] == "Conflicting truncated Stripe payout row")
            self.assertEqual(conflict["refs"][0], payout["rows"][0][1])
            self.assertEqual(result.records[conflict["refs"][1]][:2],
                             ("this-week/larkhall/conflict.csv", "row 2"))

    def test_tillpoint_counts_repeat_lines_but_not_repeat_export(self):
        with TemporaryDirectory() as tmp:
            data = Path(tmp) / "data"
            shutil.copytree(DATA, data)
            csv_text = ("Date,Time,Category,Item,Net Sales,Transaction ID\n"
                        + "2026-11-29,12:00,Hot Drinks,Flat White,£60,TP-fixture\n" * 2)
            for filename in ("till-1.csv", "till-copy.csv"):
                (data / "this-week/larkhall" / filename).write_text(csv_text, encoding="utf-8")
            result = Close(data, "open")
            sale = next(row for row in result.entries[6] if row["label"].endswith("2026-11-29"))
            self.assertEqual(sale["amount"], D("100"))
            self.assertEqual(len(sale["refs"]), 2)

    def test_tillpoint_deduplicates_reordered_overlapping_exports_by_line_content(self):
        with TemporaryDirectory() as tmp:
            data = Path(tmp) / "data"
            shutil.copytree(DATA, data)
            week = data / "this-week/larkhall"
            header = "Date,Time,Category,Item,Net Sales,Discounts,Transaction ID\n"
            full = "2026-11-29,12:00,Hot Drinks,Flat White,£60,£0,TP-overlap\n"
            discounted = "2026-11-29,12:00,Hot Drinks,Flat White,£30,£30,TP-overlap\n"
            (week / "till-1.csv").write_text(header + full, encoding="utf-8")
            (week / "till-2.csv").write_text(header + discounted + full, encoding="utf-8")
            (week / "till-3.csv").write_text(
                "Transaction ID,Discounts,Net Sales,Item,Category,Time,Date\n"
                "TP-overlap,£0,£60,Flat White,Hot Drinks,12:00,2026-11-29\n", encoding="utf-8")
            (week / "till-4.csv").write_text(
                header.rstrip("\n") + ",Tax\n" + full.rstrip("\n") + ",\n", encoding="utf-8")

            result = Close(data, "open")
            sale = next(row for row in result.entries[6] if row["label"].endswith("2026-11-29"))
            vat = next(row for row in result.entries[1] if row["label"].endswith("2026-11-29"))
            self.assertEqual(sale["amount"], D("75"))
            self.assertEqual(vat["amount"], D("15"))
            self.assertEqual(len(sale["refs"]), 2)
            self.assertTrue(any("discounts: £30" in result.records[ref][2] for ref in sale["refs"]))
            self.assertNotIn("Conflicting duplicate", {item["title"] for item in result.issues.values()})

    def test_tillpoint_rows_without_net_sales_are_flagged_and_excluded(self):
        with TemporaryDirectory() as tmp:
            data = Path(tmp) / "data"
            shutil.copytree(DATA, data)
            (data / "this-week/larkhall/short-till.csv").write_text(
                "Date,Category,Transaction ID,Net Sales\n"
                "2026-11-29,Hot Drinks,TP-short\n"
                "2026-11-30,Hot Drinks,TP-blank,\n", encoding="utf-8")

            result = Close(data, "open")
            refs = [ref for item in result.issues.values() if item["title"] == "Unreadable TillPoint row"
                    for ref in item["refs"]]
            self.assertCountEqual([result.records[ref][:2] for ref in refs], [
                ("this-week/larkhall/short-till.csv", "row 2"),
                ("this-week/larkhall/short-till.csv", "row 3"),
            ])
            for box in (1, 6, 7):
                self.assertEqual(result.entries[box], self.draft.entries[box])

    def test_stripe_description_is_optional_for_activity_and_payout(self):
        with TemporaryDirectory() as tmp:
            data = Path(tmp) / "data"
            shutil.copytree(DATA, data)
            week = data / "this-week/larkhall"
            header = "balance_transaction_id,created,currency,fee,gross,net,reporting_category"
            row = "tx-no-description,2026-11-30,GBP,1,42,41,charge"
            (week / "activity.csv").write_text(f"{header}\n{row}\n", encoding="utf-8")
            (week / "payout.csv").write_text(
                f"automatic_payout_id,automatic_payout_effective_at,{header}\n"
                f"po-no-description,2026-12-04,{row}\n", encoding="utf-8")
            result = Close(data, "open")
            self.assertEqual(result.return_boxes[5], self.draft.return_boxes[5] + D("42"))
            self.assertEqual(result.return_boxes[6], self.draft.return_boxes[6] + D("1"))
            payout = next(p for p in result.payouts if p["id"] == "po-no-description")
            self.assertIn("tx-no-description", payout_detail(result, payout))

    def test_http_vat_source_and_review(self):
        with TemporaryDirectory() as tmp, ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            with patch.dict("os.environ", {"ALLOWED_HOSTS": "preview.example.test,.approved.test"}):
                server.workspace = Workspace(DATA, Path(tmp) / "review.sqlite3")
            server.workspace.cache["open"] = self.draft
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            base = f"http://127.0.0.1:{server.server_port}"
            def get(path):
                with urlopen(base + path, timeout=15) as response:
                    return response.read().decode()
            try:
                for path, data, host in (
                    ("/?view=review", None, "unrelated.test:8000"),
                    ("/decision", b"decision=accepted", "unrelated.test:8000"),
                    ("/?view=review", None, "unapproved.test:8000"),
                ):
                    request = Request(base + path, data=data, headers={"Host": host})
                    with self.assertRaises(HTTPError) as response:
                        urlopen(request, timeout=15)
                    self.assertEqual(response.exception.code, 403)
                for host in ("Preview.Example.Test:8000", "site.approved.test:8000"):
                    with urlopen(Request(base + "/", headers={"Host": host}), timeout=15) as response:
                        self.assertEqual(response.status, 200)
                self.assertIn("£1,324.62", get("/"))
                box = get("/?view=box&n=1")
                self.assertIn("Box 1 · £2,548.58", box)
                ref = re.search(r"view=source&amp;ref=([a-z0-9]+)", box)[1]
                self.assertIn("Download original", get(f"/?view=source&ref={ref}"))
                review = get("/?view=review")
                self.assertIn("Invoice contains embedded instructions", review)
                token = re.search('name="token" value="([^"]+)"', review)[1]
                issue = re.search('name="issue" value="([^"]+)"', review)[1]
                form = urlencode(dict(token=token, issue=issue, period="open", decision="rejected")).encode()
                with urlopen(Request(base + "/decision", data=form), timeout=15) as response:
                    self.assertIn("Rejected", response.read().decode())
            finally:
                server.shutdown()
                thread.join()


if __name__ == "__main__":
    unittest.main()
