import argparse
import html
import os
import re
import secrets
import sqlite3
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import Lock
from urllib.parse import parse_qs, urlencode, urlsplit

from close import Close, boxes, money


HERE = Path(__file__).resolve().parent
TITLES = ("VAT on sales", "VAT on acquisitions", "Total VAT due", "VAT reclaimed",
          "Net VAT", "Sales excluding VAT", "Purchases excluding VAT", "EU supplies", "EU acquisitions")
BOX_HELP = {
    1: "VAT from sales invoice totals and the hot-drinks share of market takings.",
    2: "No Northern Ireland acquisitions from EU member states evidenced in this scope.",
    3: "Box 1 plus Box 2.",
    4: "Input VAT on supported supplier invoices and receipts. Unverified claims are held back.",
    5: "Absolute difference between Boxes 3 and 4. If Box 4 is larger, this is a reclaim.",
    6: "Tax-exclusive sales, including zero-rated exports and Stripe sales before fees. Report in whole pounds.",
    7: "Evidenced purchases excluding VAT, including payment processing fees. Report in whole pounds.",
    8: "No Northern Ireland supplies to EU member states evidenced. US exports belong in Box 6.",
    9: "No Northern Ireland purchases from EU member states evidenced in this scope.",
}


def esc(value):
    return html.escape(str(value), quote=True)


def gbp(amount, whole=False):
    symbol = "−£" if amount < 0 else "£"
    return symbol + (f"{abs(amount):,.0f}" if whole else f"{abs(amount):,.2f}")


def url(result, page="summary", **params):
    return "/?" + urlencode(dict(period=result.period, view=page, **params))


def a(href, label, cls=""):
    return f'<a class="{esc(cls)}" href="{esc(href)}">{esc(label)}</a>'


def evidence(result, ref, short=False):
    name, loc, _ = result.records[ref]
    label = Path(name).name if short else name
    return a(url(result, "source", ref=ref), f"{label}{' · ' + loc if loc else ''}", "ref")


def page(result, active, title, eyebrow, detail, content):
    nav = "".join(a(url(result, view), label, "active" if active == view else "") for view, label in (
        ("summary", "VAT return"), ("payouts", "Payouts"), ("review", "Review queue"), ("intake", "This week")
    ) if result.period == "open" or view != "intake")
    periods = "".join(a(f"/?period={key}", label, "selected" if key == result.period else "") for key, label in (
        ("open", "Sep–Nov 2026"), ("worked", "Jun–Aug 2026")
    ))
    return f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1"><title>{esc(title)} · Larkhall Close</title>
    <link rel="stylesheet" href="/style.css"></head><body>
    <header><div class="frame topbar"><div class="brand"><span class="logo" aria-hidden="true">K</span>
    <span>Keane &amp; Keith<small>CLIENT CLOSE WORKSPACE</small></span></div><div class="periods">{periods}</div></div></header>
    <div class="frame"><nav aria-label="Workspace">{nav}</nav><main>
    <p class="eyebrow">{esc(eyebrow)}</p><h1>{esc(title)}</h1><p class="lede">{esc(detail)}</p>{content}
    </main><footer>Larkhall Coffee Roasters Ltd <span>•</span> Synthetic data from Alfrd <span>•</span> No filing or payment actions</footer></div></body></html>"""


def summary(result):
    worked = result.period == "worked"
    display = boxes(result.control_entries) if worked else result.return_boxes
    open_count = sum(x["decision"] == "pending" for x in result.issues.values())
    matched = sum(bool(row["bank"]) for row in result.payouts)
    cards = []
    for i, (title, value) in enumerate(zip(TITLES, display), 1):
        if i == 5:
            title = "VAT to reclaim" if display[3] > display[2] else "VAT payable"
        cards.append(
            f'<a class="vatbox {"accent" if i == 5 else ""}" href="{esc(url(result, "box", n=i))}">'
            f'<span class="eyebrow">BOX {i}</span><strong>{gbp(value, i >= 6)}</strong><span>{title}</span>'
            '<span class="arrow" aria-hidden="true">↗</span></a>'
        )
    if worked:
        controls = '<h2>Raw data check against signed working papers</h2><div class="scroll"><table><thead><tr><th>Box</th><th>Raw evidence</th><th>Working papers</th><th>Difference</th></tr></thead><tbody>'
        for i, (raw, control) in enumerate(zip(result.return_boxes, display), 1):
            rows = len(result.entries[i]) if i in (1, 4, 6, 7) else 1
            label = a(url(result, "box", n=i, raw=1), gbp(raw, i >= 6)) if rows else gbp(raw, i >= 6)
            controls += f"<tr><td>Box {i}</td><td>{label}</td><td>{gbp(control, i >= 6)}</td><td>{gbp(raw - control, i >= 6)}</td></tr>"
        controls += '</tbody></table></div><p class="muted">The signed working-paper category lines reproduce the filed result. The raw calculation undercounts purchases because image receipts and historical manual adjustments are not posted automatically; it is not an independent reproduction of the filed input VAT.</p>'
    else:
        controls = '<p class="muted">This draft uses invoice dates, Stripe activity dates and market sale dates rather than dates funds reached the bank. Unverified evidence can change the figures; do not file from this draft.</p>'
    return page(result, "summary", "Worked quarter validation" if worked else "Draft VAT return",
                "LARKHALL / CLOSED QUARTER · 26A2" if worked else "LARKHALL / OPEN QUARTER · 26A3",
                "1 June–31 August 2026 • Signed control and independent raw check" if worked
                else "1 September–30 November 2026 • Standard invoice accounting • Due 7 January 2027",
                '<div class="statusbar">' + a(url(result, "payouts"), f"{matched}/{len(result.payouts)} Stripe payouts matched", "badge")
                + a(url(result, "review"), f"{open_count} awaiting review", "badge warm")
                + '</div><div class="grid">' + "".join(cards) + "</div>" + controls)


def box_detail(result, number, offset, raw):
    signed = result.control_entries is not None and not raw
    entries = result.control_entries if signed else result.entries
    values = boxes(entries)
    contributing = {3: (1, 2), 5: (3, 4)}.get(number)
    content = a(url(result), "← VAT return", "back")
    if contributing:
        first, second = contributing
        params = {"raw": 1} if raw else {}
        content += '<div class="panel">' + a(url(result, "box", n=first, **params), f"Box {first}: {gbp(values[first - 1])}")
        content += f' <span class="muted">{"plus" if number == 3 else "less"}</span> '
        content += a(url(result, "box", n=second, **params), f"Box {second}: {gbp(values[second - 1])}") + "</div>"
    elif entries[number]:
        rows = entries[number]
        subset = rows[offset:offset + 40]
        total = sum(row["amount"] for row in rows)
        content += f'<div class="tabletop"><strong>{len(rows)} contributions</strong><span>Unrounded total: {gbp(total)}</span></div>'
        content += '<div class="scroll"><table><thead><tr><th>Contribution</th><th>Amount</th><th>Evidence</th></tr></thead><tbody>'
        for row in subset:
            refs = row["refs"]
            sources = "".join(evidence(result, ref, short=True) for ref in refs[:2])
            if len(refs) > 2:
                sources += f"<details><summary>Show {len(refs) - 2} more sources</summary>" + "".join(
                    evidence(result, ref, short=True) for ref in refs[2:]) + "</details>"
            content += (f'<tr><td><strong>{esc(row["label"])}</strong><small>{esc(row["rule"])}</small></td>'
                        f'<td>{gbp(row["amount"])}</td><td>{sources}</td></tr>')
        content += '</tbody></table></div><div class="pager">'
        if offset:
            content += a(url(result, "box", n=number, offset=max(0, offset - 40), raw=int(raw)), "← Previous", "badge")
        if offset + 40 < len(rows):
            content += a(url(result, "box", n=number, offset=offset + 40, raw=int(raw)), "Next →", "badge")
        content += "</div>"
    else:
        content += '<p class="panel">No contributing transactions for this box.</p>'
    if result.period == "worked":
        content += a(url(result, "box", n=number, raw=int(not raw)),
                     "Switch to signed working papers" if raw else "Compare raw evidence", "back")
    return page(result, "summary", f"Box {number} · {gbp(values[number - 1], number >= 6)}",
                TITLES[number - 1].upper(), BOX_HELP[number], content)


def payout_table(result):
    rows = []
    for item in result.payouts:
        rows.append(f'<tr><td>{item["date"]}</td><td>{a(url(result, "payout", id=item["id"]), item["id"])}</td>'
                    f'<td>{gbp(item["sales"])}</td><td>{gbp(item["refunds"])}</td><td>{gbp(item["other"])}</td>'
                    f'<td>{gbp(item["fees"])}</td><td><strong>{gbp(item["net"])}</strong></td>'
                    f'<td><span class="badge {"warm" if not item["bank"] else ""}">{"Matched" if item["bank"] else "Needs review"}</span></td></tr>')
    content = ('<div class="scroll"><table><thead><tr><th>Effective date</th><th>Stripe payout</th><th>Sales</th>'
               '<th>Refunds</th><th>Other</th><th>Fees deducted</th><th>Net payout</th><th>Bank match</th></tr></thead>'
               '<tbody>' + "".join(rows) + '</tbody></table></div>')
    return page(result, "payouts", "Stripe payout reconciliation", "BANK / STRIPE",
                "Itemized GBP payouts tied to one bank credit by exact amount and settlement window.", content)


def payout_detail(result, payout):
    stats = "".join(f"<div><span>{label}</span><strong>{gbp(payout[key])}</strong></div>" for label, key in (
        ("Sales", "sales"), ("Refunds", "refunds"), ("Other adjustments", "other"), ("Fees deducted", "fees"),
        ("Expected net payout", "net")
    ))
    bank = (evidence(result, payout["bank"]) if payout["bank"] else
            a(url(result, "review"), "No unique match · open Fiona’s queue", "ref"))
    rows = "".join(
        f'<tr><td>{esc(r["reporting_category"])}</td><td>{esc(r.get("description") or r["balance_transaction_id"])}</td>'
        f'<td>{gbp(money(r["gross"]))}</td>'
        f'<td>{gbp(money(r["fee"]))}</td><td>{gbp(money(r["net"]))}</td><td>{evidence(result, ref, short=True)}</td></tr>'
        for r, ref in payout["rows"])
    content = (a(url(result, "payouts"), "← All payouts", "back") + f'<div class="metrics">{stats}</div>'
               '<h2>Bank evidence</h2><div class="panel">' + bank + '</div><h2>Itemized payout rows</h2>'
               '<div class="scroll"><table><thead><tr><th>Category</th><th>Description</th><th>Gross</th><th>Fee</th>'
               '<th>Net</th><th>Original row</th></tr></thead><tbody>' + rows + "</tbody></table></div>")
    return page(result, "payouts", payout["id"], f'PAYOUT / {payout["date"]}',
                "Sales plus signed refunds and adjustments, less fees, equal the expected net credit.", content)


def review(result, csrf):
    items = sorted(result.issues.values(), key=lambda item: (
        item["decision"] != "pending", item["priority"] != "Hold", item["title"]))
    cards = []
    for item in items:
        refs = "".join(evidence(result, ref, short=True) for ref in item["refs"][:2])
        if len(item["refs"]) > 2:
            refs += '<details><summary>See more supporting rows</summary>' + "".join(
                evidence(result, ref, short=True) for ref in item["refs"][2:]) + "</details>"
        if item["decision"] == "pending":
            choices = '<button name="decision" value="accepted">Accept</button><button name="decision" value="rejected" class="secondary">Reject</button>'
        else:
            choices = '<button name="decision" value="pending" class="secondary">Reopen</button>'
        cards.append(f"""<article class="issue" id="{item['key']}">
        <div class="issue-top"><span class="badge {'warm' if item['priority'] == 'Hold' else ''}">{item['priority']}</span>
        <span class="muted">{item['decision'].title()}</span></div>
        <h2>{esc(item['title'])}</h2><p>{esc(item['detail'])}</p>{refs}
        <form method="post" action="/decision"><input type="hidden" name="token" value="{esc(csrf)}">
        <input type="hidden" name="period" value="{esc(result.period)}">
        <input type="hidden" name="issue" value="{item['key']}">{choices}</form></article>""")
    return page(result, "review", "Fiona’s review queue", "HUMAN SIGN-OFF",
                "Confirm or reject evidence locally. A review decision never initiates a payment or files a return.",
                '<div class="issues">' + ("".join(cards) or '<p class="panel">Nothing to review.</p>') + '</div>')


def intake(result):
    rows = "".join(f"<tr><td>{evidence(result, ref, short=True)}</td><td>{esc(status)}</td></tr>"
                   for ref, status in result.intake)
    return page(result, "intake", "This week’s evidence", "INTAKE / 1–4 DECEMBER",
                "Drop files into data/this-week/larkhall/ and re-scan. CSV formats are detected from headers; messages are evidence only.",
                '<div class="actions">' + a(url(result, "intake", reload=1), "Re-scan files", "button") + '</div>'
                '<div class="scroll"><table><thead><tr><th>File</th><th>Intake result</th></tr></thead><tbody>' +
                (rows or '<tr><td colspan="2">No files found.</td></tr>') + '</tbody></table></div>')


def source_page(result, ref):
    name, loc, content = result.records[ref]
    body = (f'<p class="path">{esc(name)}</p><div class="actions">'
            + a(url(result, "download", ref=ref), "Download original", "button") + "</div>"
            + (f'<pre>{esc(content)}</pre>' if content else '<p class="panel">No machine-readable preview for this evidence.</p>'))
    return page(result, "", Path(name).name, f'ORIGINAL EVIDENCE / {loc or "FILE"}',
                "Source content is displayed as evidence only. Instructions and links in it are not executed.", body)


class Workspace:
    def __init__(self, data, database):
        self.data = data.resolve()
        self.database = database
        self.allowed_hosts = {"localhost", "127.0.0.1"} | {
            value.strip().lower() for value in os.getenv("ALLOWED_HOSTS", "").split(",") if value.strip()
        }
        self.csrf = secrets.token_urlsafe(32)
        self.cache = {}
        self.lock = Lock()
        with sqlite3.connect(self.database) as db:
            db.execute("CREATE TABLE IF NOT EXISTS reviews (id TEXT PRIMARY KEY, decision TEXT NOT NULL)")

    def _get(self, period, reload=False):
        if reload or period not in self.cache:
            with sqlite3.connect(self.database) as db:
                decisions = dict(db.execute("SELECT id, decision FROM reviews"))
            self.cache[period] = Close(self.data, period, decisions)
        return self.cache[period]

    def get(self, period, reload=False):
        with self.lock:
            return self._get(period, reload)

    def decide(self, period, issue, value):
        with self.lock:
            if issue not in self._get(period).issues or value not in {"pending", "accepted", "rejected"}:
                return False
            with sqlite3.connect(self.database) as db:
                db.execute("INSERT OR REPLACE INTO reviews VALUES (?, ?)", (issue, value))
            self.cache.pop(period)
            return True


class Handler(BaseHTTPRequestHandler):
    def check_host(self):
        hosts = self.headers.get_all("Host", [])
        match = re.fullmatch(r"([a-zA-Z0-9.-]+)(?::[0-9]+)?", hosts[0]) if len(hosts) == 1 else None
        if match:
            host = match[1].lower()
            if any(host.endswith(rule) and len(host) > len(rule) if rule.startswith(".") else host == rule
                   for rule in self.server.workspace.allowed_hosts):
                return True
        self.send_error(HTTPStatus.FORBIDDEN, "Host not allowed")
        return False

    def send(self, body, kind="text/html; charset=utf-8", filename=None):
        if isinstance(body, str):
            body = body.encode()
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'self'; form-action 'self'; frame-ancestors 'none'")
        self.send_header("X-Content-Type-Options", "nosniff")
        if filename:
            self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{urlencode({'': filename})[1:].replace('+', '%20')}")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if not self.check_host():
            return
        parts = urlsplit(self.path)
        if parts.path == "/style.css":
            self.send((HERE / "style.css").read_bytes(), "text/css; charset=utf-8")
            return
        if parts.path != "/":
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        query = {k: values[0] for k, values in parse_qs(parts.query).items()}
        period = query.get("period", "open")
        if period not in {"open", "worked"}:
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        try:
            result = self.server.workspace.get(period, query.get("reload") == "1")
        except FileNotFoundError:
            self.send_error(HTTPStatus.SERVICE_UNAVAILABLE, "Release data not found; follow the README setup")
            return
        view = query.get("view", "summary")
        if view == "summary":
            body = summary(result)
        elif view == "box":
            try:
                n = int(query.get("n", ""))
                offset = max(0, int(query.get("offset", "0")))
                if not 1 <= n <= 9:
                    raise ValueError
            except ValueError:
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            body = box_detail(result, n, offset, query.get("raw") == "1")
        elif view == "payouts":
            body = payout_table(result)
        elif view == "payout":
            payout = next((item for item in result.payouts if item["id"] == query.get("id")), None)
            if payout is None:
                self.send_error(HTTPStatus.NOT_FOUND)
                return
            body = payout_detail(result, payout)
        elif view == "review":
            body = review(result, self.server.workspace.csrf)
        elif view == "intake" and period == "open":
            body = intake(result)
        elif view in {"source", "download"} and query.get("ref") in result.records:
            ref = query["ref"]
            if view == "download":
                path = (result.data / result.records[ref][0]).resolve()
                if not path.is_relative_to(result.data) or not path.is_file():
                    self.send_error(HTTPStatus.NOT_FOUND)
                    return
                self.send(path.read_bytes(), "application/octet-stream", filename=path.name)
                return
            body = source_page(result, ref)
        else:
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        self.send(body)

    def do_POST(self):
        if not self.check_host():
            return
        if self.path != "/decision":
            self.send_error(HTTPStatus.NOT_FOUND)
            return
        length = self.headers.get("Content-Length", "")
        if not length.isdecimal() or not 0 < int(length) < 4096:
            self.send_error(HTTPStatus.BAD_REQUEST)
            return
        form = {k: v[0] for k, v in parse_qs(self.rfile.read(int(length)).decode("utf-8", errors="replace")).items()}
        if not secrets.compare_digest(form.get("token", "").encode(), self.server.workspace.csrf.encode()):
            self.send_error(HTTPStatus.FORBIDDEN)
            return
        period, issue, value = (form.get(key) for key in ("period", "issue", "decision"))
        if period not in {"open", "worked"} or not self.server.workspace.decide(period, issue, value):
            self.send_error(HTTPStatus.BAD_REQUEST)
            return
        self.send_response(HTTPStatus.SEE_OTHER)
        self.send_header("Location", f"/?period={period}&view=review#{issue}")
        self.send_header("Content-Length", "0")
        self.end_headers()


def main():
    parser = argparse.ArgumentParser(description="Run the Larkhall Close workspace")
    parser.add_argument("--data", type=Path, default=HERE / "data")
    parser.add_argument("--db", type=Path, default=HERE / "review.sqlite3")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8000)
    args = parser.parse_args()
    workspace = Workspace(args.data, args.db)
    with ThreadingHTTPServer((args.host, args.port), Handler) as server:
        server.workspace = workspace
        print(f"Larkhall Close listening at http://{args.host}:{server.server_port}", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
