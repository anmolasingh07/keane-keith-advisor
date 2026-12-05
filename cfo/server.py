"""A small web app: Maya's chat, Fiona's review queue, and the evidence behind every line.

Nothing reaches Maya until Fiona approves it, and every decision is appended to data/approvals.jsonl.
Run:  python -m cfo.server   then open http://localhost:8765
"""
from __future__ import annotations

import csv
import datetime as dt
import io
import json
import os
import re
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import sources as S
from .engine import Deal, Engine, Scenario
from .insights import Advisor
from .model import Book, Model
from .narrator import number_guard, polish, render

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA = os.path.join(ROOT, "data")
LOG = os.path.join(DATA, "approvals.jsonl")
LOCK = threading.Lock()

STATE = {"queue": {}, "thread": []}


def boot():
    book = Book.load()
    model = Model(book)
    adv = Advisor(model)
    STATE.update(book=book, model=model, adv=adv, engine=Engine(model))
    # Speak first: the November close opener is waiting for Fiona before anyone asks.
    enqueue(adv.what_changed(), asked_by=None)
    # Maya's real messages from the pack, so the chat starts where it really is.
    STATE["thread"] = [
        {"who": "Maya", "when": "24/11/2026 15:18", "text": "Sales are up but the bank keeps going down. Why?",
         "src": {"file": "clients/larkhall/whatsapp/WhatsApp Chat - Maya Fernandes/_chat.txt"}},
        {"who": "Maya", "when": "01/12/2026 18:34", "text": "did you see the email?? can I take it?? 😳",
         "src": {"file": "this-week/larkhall/whatsapp/WhatsApp Chat - Maya Fernandes/_chat.txt"}},
    ]
    for line in log_entries():
        if line["decision"] == "approved":
            STATE["thread"].append({"who": "Keane & Keith", "when": line["ts"], "text": line["text"], "advice": line["advice_id"]})


def log_entries():
    if not os.path.exists(LOG):
        return []
    with open(LOG) as fh:
        return [json.loads(l) for l in fh if l.strip()]


def enqueue(advice, asked_by="Maya"):
    draft = render(advice)
    text, report = polish(draft)
    item = {"advice": advice.to_dict(), "draft": draft, "text": text, "llm": report, "asked_by": asked_by,
            "created": dt.datetime.now().isoformat(timespec="seconds"), "status": "pending"}
    STATE["queue"][item["advice"]["id"]] = item
    return item


# ------------------------------------------------------------------ routing a question to a driver change
def route(text: str):
    t = text.lower()
    adv: Advisor = STATE["adv"]
    price = re.search(r"£\s?(\d+(?:\.\d+)?)", t)
    days = re.search(r"(\d+)\s*-?\s*day", t)
    kg = re.search(r"(\d[\d,]*)\s*kg", t)
    fx = re.search(r"(?:dollar|usd|\$)[^\d]*(\d+)\s*%", t)
    if any(w in t for w in ("steamline", "take it", "deal", "café chain", "cafe chain", "priya")) or price or days:
        return adv.steamline(price=float(price.group(1)) if price else None,
                             terms=int(days.group(1)) if days else 60,
                             kg_month=float(kg.group(1).replace(",", "")) if kg else 1400,
                             fx_shock=int(fx.group(1)) / 100 if fx else 0.0)
    if any(w in t for w in ("bank", "cash", "going down", "money", "balance")):
        return adv.why_bank_down()
    if any(w in t for w in ("changed", "month", "november", "update")):
        return adv.what_changed()
    return None


# ------------------------------------------------------------------ source viewer (read-only, inside the pack)
def source_snippet(file: str, row=None, page=None, line=None):
    path = os.path.realpath(os.path.join(S.PACK, file))
    if not path.startswith(os.path.realpath(S.PACK) + os.sep) or not os.path.exists(path):
        return {"error": "not in the pack"}
    if path.endswith(".csv"):
        raw = open(path, "rb").read()
        try:
            txt = raw.decode("utf-8-sig")
        except UnicodeDecodeError:
            txt = raw.decode("cp1252")
        rows = txt.splitlines()
        r = int(row or 1)
        lo, hi = max(1, r - 2), min(len(rows), r + 2)
        return {"file": file, "kind": "csv", "header": rows[0], "lines": [{"n": i, "text": rows[i - 1], "hit": i == r} for i in range(lo, hi + 1)]}
    if path.endswith(".pdf"):
        lines = [x for x in S.pdf_lines(path)]
        out = [{"n": f"p{p}:{n}", "text": t, "hit": (page and int(page) == p and line and int(line) == n)} for p, n, t in lines]
        return {"file": file, "kind": "pdf", "lines": out}
    if path.endswith(".eml") or path.endswith(".txt") or path.endswith(".md"):
        txt = open(path, encoding="utf-8", errors="replace").read()
        if path.endswith(".eml"):
            txt = S.read_email(path)
            txt = f"From: {txt['from']}\nDate: {txt['date']}\nSubject: {txt['subject']}\n\n{txt['body']}"
        return {"file": file, "kind": "text", "lines": [{"n": i, "text": t, "hit": False} for i, t in enumerate(txt.splitlines()[-60:], 1)]}
    if path.endswith(".xlsx"):
        return {"file": file, "kind": "text", "lines": [{"n": 1, "text": "Spreadsheet: open the file to see the row.", "hit": True}]}
    return {"file": file, "kind": "text", "lines": []}


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, obj, code=200, ctype="application/json"):
        body = obj if isinstance(obj, (bytes, bytearray)) else json.dumps(obj, default=str).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(n) or b"{}")

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        q = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
        m: Model = STATE["model"]
        if u.path in ("/", "/index.html"):
            return self.send(open(os.path.join(ROOT, "web", "index.html"), "rb").read(), ctype="text/html; charset=utf-8")
        if u.path == "/api/state":
            return self.send({
                "thread": STATE["thread"],
                "queue": [i for i in STATE["queue"].values() if i["status"] == "pending"],
                "findings": STATE["adv"].fiona_queue(),
                "log": log_entries()[-20:],
                "drivers": [m.facts[k].as_dict() for k in (
                    "cash_now", "kg_month", "arch_rival_price", "green_cost_per_kg_billed", "roast_yield", "days_to_pay_avg",
                    "running_costs_month", "packaging_per_kg", "energy_per_kg", "debtors_overdue", "green_open",
                    "roast_capacity_kg_month", "extra_labour_month", "steamline_delivery_cost") if k in m.facts],
            })
        if u.path == "/api/fact":
            f = m.facts.get(q.get("key", ""))
            return self.send(f.as_dict() if f else {"error": "unknown fact"}, 200 if f else 404)
        if u.path == "/api/source":
            return self.send(source_snippet(q.get("file", ""), q.get("row"), q.get("page"), q.get("line")))
        if u.path == "/api/forecast":
            e: Engine = STATE["engine"]
            base = e.run(Scenario())
            deal = None
            if q.get("price"):
                deal = e.run(Scenario({}, Deal(price_per_kg=float(q["price"]), terms_days=int(q.get("terms", 60)),
                                              kg_month=float(q.get("kg", 1400)))))
            return self.send({"base": [(r["week"], r["balance"]) for r in base["series"]],
                              "deal": [(r["week"], r["balance"]) for r in deal["series"]] if deal else None})
        return self.send({"error": "not found"}, 404)

    def do_POST(self):
        u = urllib.parse.urlparse(self.path)
        b = self.body()
        if u.path == "/api/ask":
            text = (b.get("text") or "").strip()
            with LOCK:
                STATE["thread"].append({"who": "Maya", "when": dt.datetime.now().strftime("%d/%m/%Y %H:%M"), "text": text})
                adv = route(text)
                if adv is None:
                    STATE["thread"].append({"who": "Keane & Keith", "when": "", "text": "Thanks Maya, I've passed this to Fiona, who'll come back to you.", "auto": True})
                    return self.send({"routed": None})
                item = enqueue(adv)
                STATE["thread"].append({"who": "Keane & Keith", "when": "", "auto": True,
                                        "text": "Good question. I've worked it out from your books and Fiona is checking it now."})
            return self.send({"routed": adv.intent, "item": item})
        if u.path == "/api/decide":
            with LOCK:
                item = STATE["queue"].get(b.get("id"))
                if not item:
                    return self.send({"error": "unknown item"}, 404)
                decision = b.get("decision")
                text = b.get("text") or item["text"]
                bad = number_guard(text, item["draft"])
                if decision == "approved" and bad and not b.get("override"):
                    return self.send({"error": "numbers changed", "numbers": bad}, 409)
                edited = text.strip() != item["text"].strip()
                if decision == "approved":
                    text = text.replace("Fiona will check this before you rely on it.", "Checked by Fiona at Keane & Keith.")
                entry = {"ts": dt.datetime.now().isoformat(timespec="seconds"), "advice_id": item["advice"]["id"],
                         "intent": item["advice"]["intent"], "decision": decision, "reviewer": "Fiona Keane",
                         "text": text, "edited": edited, "actions_approved": b.get("actions", []),
                         "note": b.get("note", ""), "numbers_overridden": bad if b.get("override") else []}
                os.makedirs(DATA, exist_ok=True)
                with open(LOG, "a") as fh:
                    fh.write(json.dumps(entry) + "\n")
                item["status"] = decision
                if decision == "approved":
                    STATE["thread"].append({"who": "Keane & Keith", "when": entry["ts"], "text": text, "advice": entry["advice_id"]})
            return self.send({"ok": True, "entry": entry})
        return self.send({"error": "not found"}, 404)


def main():
    boot()
    port = int(os.environ.get("PORT", 8765))
    print(f"Larkhall advisor on http://localhost:{port}  (pack: {S.PACK})")
    ThreadingHTTPServer(("0.0.0.0", port), H).serve_forever()


if __name__ == "__main__":
    main()
