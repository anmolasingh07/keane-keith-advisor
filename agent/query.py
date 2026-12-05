"""Query tools over close.py records: sales, costs and bank lines, grouped and totalled in Decimal.

Every result is registered as a derived fact {id, label, period, value, unit, op, input_ids, sources, method}
in the per-question ledger (a dict of fact id -> fact), so the planner can cite it and the source drawer
can open its rows. Sources are Close.records keys. Nothing here reads text inside documents as instructions;
document text is only parsed for names, dates and amounts.
"""
import hashlib
import json
import re
from collections import defaultdict
from datetime import date
from decimal import Decimal
from pathlib import PurePosixPath

from close import day, money

ZERO = Decimal("0")
CENT = Decimal("0.01")
CHANNELS = ("wholesale", "stripe", "market", "export")
GREEN_SUPPLIERS = {"Altiplano Coffee Traders", "Bluebell Coffee Imports Ltd", "Meridian Green Coffee"}
PACKAGING_SUPPLIERS = {"Northfold Labels", "Pressmark Packaging Ltd", "South London Packaging", "Vauxhall Packaging Co"}
PACKAGING_ITEMS = re.compile(r"\b(?:packing tape|dispatch labels|mailer boxes)\b", re.I)
LINE_ITEM = re.compile(r"\n([^\n£$ ][^\n£$]*(?:\n[^\n£$ ][^\n£$]*)?)\n (\d+(?:\.\d+)?) (\w+)\n £([\d,.]+)\n (\d+)%\n £([\d,.]+)")
SYNONYMS = {
    "driver": ["revenue", "sales", "channel", "share"], "drivers": ["revenue", "sales", "channel", "share"],
    "biggest": ["top", "largest", "rank", "max"], "top": ["biggest", "largest", "rank"], "largest": ["biggest", "top"],
    "revenue": ["sales", "income", "turnover"], "sales": ["revenue", "income", "turnover"],
    "income": ["revenue", "sales"], "turnover": ["revenue", "sales"],
    "owes": ["owed", "receivables", "overdue", "debtors"],
    "owed": ["receivables", "overdue", "debtors", "outstanding"], "owe": ["owed", "receivables", "overdue", "debtors"],
    "debtors": ["receivables", "owed"], "receivables": ["owed", "debtors", "overdue"],
    "spend": ["cost", "costs", "purchases", "expenses"], "spent": ["spend", "cost", "costs"],
    "cost": ["costs", "spend", "purchases", "expenses"], "costs": ["cost", "spend", "purchases", "expenses"],
    "expenses": ["costs", "spend"], "online": ["stripe"], "stripe": ["online"], "cafe": ["wholesale", "customer"],
    "cafes": ["wholesale", "customer"], "supplier": ["costs", "purchases"], "margin": ["profit", "unit"],
    "cash": ["bank"], "bank": ["cash", "balance"], "growth": ["change", "grew"], "grow": ["growth", "change"],
    "tax": ["vat", "hmrc", "paye", "nic"], "taxes": ["tax", "vat", "hmrc", "paye", "nic"],
    "hmrc": ["vat", "paye", "tax"], "vat": ["hmrc", "box"], "paye": ["payroll", "nic", "hmrc"],
    "payroll": ["staff", "paye", "salaries"], "wages": ["staff", "payroll", "salaries"],
    "salary": ["staff", "payroll", "salaries"], "salaries": ["staff", "payroll"],
}
# Bank descriptions are terse upper-case payee text; these let plain words find them.
BANK_TERMS = {
    "TAX": ["HMRC"], "TAXES": ["HMRC"], "HMRC": ["HMRC"], "VAT": ["HMRC VAT"], "PAYE": ["HMRC PAYE"],
    "NIC": ["HMRC PAYE NIC"], "NATIONAL INSURANCE": ["HMRC PAYE NIC"],
    "PAYROLL": ["SALARY", "HMRC PAYE"], "SALARY": ["SALARY"], "SALARIES": ["SALARY"], "WAGES": ["SALARY"],
    "STAFF": ["SALARY", "HMRC PAYE"], "RENT": ["STOCKWELL ARCHES LTD RENT"], "LANDLORD": ["STOCKWELL ARCHES"],
    "LOAN": ["ALDERWAY BUSINESS FIN"], "FINANCE": ["ALDERWAY BUSINESS FIN"], "INSURANCE": ["HARBOURSIDE INS"],
    "BANK FEE": ["MONTHLY ACCOUNT FEE"], "BANK FEES": ["MONTHLY ACCOUNT FEE"], "FEES": ["FEE"],
    "ONLINE": ["STRIPE"], "MARKET": ["TILLPOINT", "CASH DEPOSIT BRANCH MARKET", "BRIXTON MARKET"],
    "COURIER": ["DASHLINE COURIERS"], "DELIVERY": ["DASHLINE COURIERS"], "POSTAGE": ["ROYAL MAIL"],
    "FUEL": ["PETROL STATION"], "PETROL": ["PETROL STATION"],
}
TAX_TYPES = (("HMRC VAT", "VAT"), ("HMRC PAYE", "PAYE and NIC"), ("HMRC CT", "Corporation tax"),
             ("HMRC", "Other HMRC"))
STOPWORDS = {"the", "and", "who", "what", "which", "how", "much", "many", "did", "does", "was", "were", "are", "you",
             "your", "for", "from", "with", "that", "this", "have", "has", "can", "could", "would", "should", "most",
             "paid", "pay", "last", "previous", "past", "months", "month", "much", "our", "my", "been", "there"}
PERIOD_HELP = ("YYYY-MM or YYYY-MM/YYYY-MM. Records cover 2026-06 to 2026-11 (Jun-Aug closed quarter, "
               "Sep-Nov open quarter); default 2026-09/2026-11")
TOOLS = [
    {"name": "query_sales", "description": "Sales (VAT-exclusive revenue) from source records, grouped by channel, customer, "
     "product or month, ranked largest first. Returns derived fact ids for each group and the total.",
     "input_schema": {"type": "object", "properties": {
         "group_by": {"type": "string", "enum": ["channel", "customer", "product", "month"]},
         "period": {"type": "string", "description": PERIOD_HELP},
         "filters": {"type": "object", "description": "Optional: channel, customer, product, month (substring match)"}},
         "required": ["group_by"]}},
    {"name": "query_costs", "description": "Evidenced costs (VAT-exclusive bills, receipts, Stripe/TillPoint fees) grouped by "
     "supplier, category or month, ranked largest first. Payroll and loan interest are not included; see pnl facts.",
     "input_schema": {"type": "object", "properties": {
         "group_by": {"type": "string", "enum": ["supplier", "category", "month"]},
         "period": {"type": "string", "description": PERIOD_HELP}, "filters": {"type": "object", "description": "Optional: supplier, category, month"}},
         "required": ["group_by"]}},
    {"name": "query_bank", "description": "Bank lines whose description contains text, within a date range, money in, out or any. "
     "Returns totals in/out/net as derived fact ids plus the matching lines.",
     "input_schema": {"type": "object", "properties": {
         "text": {"type": "string"}, "date_from": {"type": "string", "description": "YYYY-MM-DD"},
         "date_to": {"type": "string"}, "direction": {"type": "string", "enum": ["in", "out", "any"]}}}},
    {"name": "query_tax", "description": "Tax paid to HMRC (VAT, PAYE and NIC, any other HMRC) from the bank, "
     "grouped by type or month, largest first, with derived fact ids. Payments are dated when they left the bank.",
     "input_schema": {"type": "object", "properties": {
         "group_by": {"type": "string", "enum": ["type", "month"]},
         "period": {"type": "string", "description": PERIOD_HELP}}}},
    {"name": "list_fact_groups", "description": "List the groups of computed facts that exist (prefix, count, example ids and labels).",
     "input_schema": {"type": "object", "properties": {}}},
]


# ---------------- helpers ----------------
QUARTERS = ("worked", "open")
COVERED = "the records cover Jun–Nov 2026 only"


def _close(period="open"):
    from engine.base import load_close
    return load_close(period)


def _own_months(close):
    return [f"{close.start.year}-{m:02d}" for m in range(close.start.month, close.end.month + 1)]


def _closes(close=None):
    return [close] if close is not None else [_close(p) for p in QUARTERS]


def _months(closes, period):
    """Months covered by period across the given quarters; months outside the records are returned separately."""
    have = [m for c in closes for m in _own_months(c)]
    if not period:
        return _own_months(closes[-1]), []
    parts = str(period).replace(" ", "").split("/")
    if not all(re.fullmatch(r"\d{4}-\d{2}", p) for p in parts) or len(parts) > 2:
        raise ValueError(f"period must be YYYY-MM or YYYY-MM/YYYY-MM, got {period!r}")
    first, last = parts[0], parts[-1]
    wanted, (y, m) = [], map(int, first.split("-"))
    while f"{y}-{m:02d}" <= last:
        wanted.append(f"{y}-{m:02d}")
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    return [w for w in wanted if w in have], [w for w in wanted if w not in have]


def _rows(row_fn, closes, months):
    return [r for c in closes for r in row_fn(c) if r["month"] in months and r["month"] in _own_months(c)]


def _bank_lines(closes):
    """Each quarter's own bank lines (each close also reads the neighbouring month, so trim to its period)."""
    return [line for c in closes for line in c.bank if c.start <= line[0] <= c.end]


def _slug(text):
    return re.sub(r"[^a-z0-9]+", "_", str(text).lower()).strip("_")[:48] or "blank"


def _q(value):
    return value.quantize(CENT)


def register(ledger, fact):
    """Add a derived fact to the per-question ledger (dict id -> fact, or an object with .add)."""
    if ledger is None:
        return fact
    if hasattr(ledger, "add") and not isinstance(ledger, dict):
        ledger.add(fact)
    else:
        ledger[fact["id"]] = fact
    return fact


def _fact(fid, label, period, value, refs, op, method, unit="GBP"):
    return {"id": fid, "label": label, "period": period, "value": float(_q(value)) if unit == "GBP" else value,
            "unit": unit, "op": op, "input_ids": [], "sources": list(dict.fromkeys(refs)), "method": method}


def _filters_key(filters):
    clean = {k: v for k, v in sorted((filters or {}).items()) if v not in (None, "")}
    return ("." + hashlib.sha1(json.dumps(clean, sort_keys=True).encode()).hexdigest()[:8]) if clean else ""


def _matches(row, filters):
    for k, v in (filters or {}).items():
        if v in (None, ""):
            continue
        if str(v).lower() not in str(row.get(k, "")).lower():
            return False
    return True


def _grouped(kind, group_by, period, filters, rows, months, missing, ledger, label_of, method):
    """Group rows {group, amount, refs}, register a fact per group and the total, ranked largest first."""
    span = f"{months[0]}/{months[-1]}" if len(months) > 1 else (months[0] if months else str(period))
    base = f"q.{kind}.{group_by}.{span.replace('/', '_')}{_filters_key(filters)}"
    groups = defaultdict(lambda: [ZERO, [], 0])
    for r in rows:
        g = groups[r[group_by]]
        g[0] += r["amount"]
        g[1].extend(r["refs"])
        g[2] += 1
    if not months:
        return {"group_by": group_by, "period": span, "total": None, "groups": [],
                "cannot_establish": f"No records for {', '.join(missing)}; " + COVERED + "."}
    total = sum((g[0] for g in groups.values()), ZERO)
    total_refs = [ref for g in groups.values() for ref in g[1]]
    note = f" Filters: {json.dumps(filters, sort_keys=True)}." if filters else ""
    total_fact = register(ledger, _fact(f"{base}.total", f"Total {label_of} {span}", span, total, total_refs,
                                        f"query_{kind}.total", method + note))
    out = []
    for name, (amount, refs, count) in sorted(groups.items(), key=lambda kv: (-kv[1][0], kv[0])):
        f = register(ledger, _fact(f"{base}.{_slug(name)}", f"{name} {label_of} {span}", span, amount, refs,
                                   f"query_{kind}.group_by.{group_by}", method + note))
        group = {"group": name, "id": f["id"], "value": f["value"], "rows": count, "share_pct": None,
                 "share_id": None, "sample_sources": f["sources"][:5]}
        if total:
            sf = _fact(f"{base}.{_slug(name)}.share", f"{name} share of {label_of} {span}", span,
                       float(_q(amount / total * 100)), refs + total_refs, "share",
                       f"{f['id']} / {total_fact['id']} x 100, rounded to 2dp.", unit="%")
            sf["input_ids"] = [f["id"], total_fact["id"]]
            register(ledger, sf)
            group.update(share_pct=sf["value"], share_id=sf["id"])
        out.append(group)
    result = {"group_by": group_by, "period": span, "total": {"id": total_fact["id"], "value": total_fact["value"]},
              "groups": out}
    if missing:
        result["cannot_establish"] = f"No records for {', '.join(missing)}; " + COVERED + "."
    return result


# ---------------- sales ----------------
def sales_rows(close=None):
    """One row per posted sale (entries[6]): month, channel, customer, product, amount, refs."""
    close = close or _close()
    activity = {ref: row for row, ref in close.activity.values()}
    rows = []
    for entry in close.entries[6]:
        refs = entry["refs"]
        file, _, content = close.records[refs[0]]
        folder = PurePosixPath(file).parent.name
        if refs[0] in activity:
            r = activity[refs[0]]
            desc = r.get("description") or entry["label"]
            product = desc.split(" - ", 1)[1].strip() if " - " in desc else desc
            rows.append(dict(month=day(r["created"]).isoformat()[:7], channel="stripe", customer="Online shop customers",
                             product=product, amount=entry["amount"], refs=refs[:1]))
        elif entry["label"].startswith("Saturday market · "):
            rows.append(dict(month=entry["label"].rsplit(" · ", 1)[1][:7], channel="market", customer="Brixton market customers",
                             product="Market takings (hot drinks and beans, ex VAT)", amount=entry["amount"], refs=refs))
        elif folder == "sales-invoices":
            month = day(re.search(r"^Date\s+(\S+)", content, re.M)[1]).isoformat()[:7]
            channel = "export" if "Halfmoon Coffee Bar" in content else "wholesale"
            m = re.search(r"PAYMENT DETAILS\n(.+)", content)
            customer = m[1].strip() if m else entry["label"]
            items = [(" ".join(d.split()), money(net)) for d, _, _, _, _, net in LINE_ITEM.findall(content)]
            if channel == "wholesale" and items and sum((n for _, n in items), ZERO) == entry["amount"]:
                for product, net in items:
                    rows.append(dict(month=month, channel=channel, customer=customer, product=product, amount=net, refs=refs))
            else:
                product = "Halfmoon export invoice" if channel == "export" else f"Invoice {entry['label']} (lines not itemised)"
                rows.append(dict(month=month, channel=channel, customer=customer, product=product,
                                 amount=entry["amount"], refs=refs))
    return rows


def query_sales(group_by="channel", period=None, filters=None, ledger=None, close=None):
    if group_by not in ("channel", "customer", "product", "month"):
        raise ValueError("group_by must be channel, customer, product or month")
    closes = _closes(close)
    months, missing = _months(closes, period)
    rows = [r for r in _rows(sales_rows, closes, months) if _matches(r, filters)]
    method = ("Sum of VAT-exclusive sales posted by close.py (entries for Box 6): wholesale and export invoices by tax point "
              "(export converted at the invoice-month HMRC rate), Stripe charges and refunds by activity date before fees, "
              "market takings less hot-drinks VAT; grouped by " + group_by + ".")
    return _grouped("sales", group_by, period, filters, rows, months, missing, ledger, "sales", method)


# ---------------- costs ----------------
def cost_rows(close=None):
    """One row per posted cost (entries[7]): month, supplier, category, amount, refs."""
    close = close or _close()
    activity = {ref: row for row, ref in close.activity.values()}
    rows = []
    for entry in close.entries[7]:
        refs, label = entry["refs"], entry["label"]
        file, _, content = close.records[refs[0]]
        folder = PurePosixPath(file).parent.name
        if refs[0] in activity:
            month, supplier, category = day(activity[refs[0]]["created"]).isoformat()[:7], "Stripe", "processing_fees"
        elif label.startswith("TillPoint fee · "):
            month, supplier, category = label.rsplit(" · ", 1)[1][:7], "TillPoint", "processing_fees"
        elif folder in ("bills", "receipts"):
            month = day(re.search(r"^Date\s+(\S+)", content, re.M)[1]).isoformat()[:7]
            supplier = content.splitlines()[0].strip()
            if supplier in GREEN_SUPPLIERS:
                category = "green_coffee"
            elif supplier in PACKAGING_SUPPLIERS or (folder == "receipts" and supplier == "Supplies Online"
                                                     and PACKAGING_ITEMS.search(content)):
                category = "packaging"
            elif supplier == "Stockwell Arches Ltd" and label.startswith("SA-RENT-"):
                category = "rent"
            elif supplier == "Brewline Equipment Ltd" and "Industrial Bulk Grinder" in content:
                category = "capital_equipment"
            else:
                category = "other"
        else:
            continue
        rows.append(dict(month=month, supplier=supplier, category=category, amount=entry["amount"], refs=refs))
    return rows


def query_costs(group_by="supplier", period=None, filters=None, ledger=None, close=None):
    if group_by not in ("supplier", "category", "month"):
        raise ValueError("group_by must be supplier, category or month")
    closes = _closes(close)
    months, missing = _months(closes, period)
    rows = [r for r in _rows(cost_rows, closes, months) if _matches(r, filters)]
    method = ("Sum of VAT-exclusive costs posted by close.py (entries for Box 7): bills and receipts by document date "
              "(USD at the invoice-month HMRC rate), Stripe and TillPoint fees; grouped by " + group_by +
              ". Excludes payroll, loan interest, bank charges and costs without a text-extractable document.")
    result = _grouped("costs", group_by, period, filters, rows, months, missing, ledger, "costs", method)
    result["not_included"] = "Payroll, loan interest, bank fees and undocumented card spends (see pnl.* facts and flags)."
    return result


# ---------------- bank ----------------
def query_bank(text="", date_from=None, date_to=None, direction="any", ledger=None, close=None):
    closes = _closes(close)
    first = day(date_from) if date_from else closes[-1].start
    last = day(date_to) if date_to else closes[-1].end
    if direction not in ("in", "out", "any"):
        raise ValueError("direction must be in, out or any")
    needle = " ".join((text or "").upper().split())
    terms = bank_terms(needle)
    lines = [(d, t, a, ref) for d, t, a, ref in _bank_lines(closes) if first <= d <= last
             and (not terms or any(term in t.upper() for term in terms))
             and (direction == "any" or (direction == "in" and a > 0) or (direction == "out" and a < 0))]
    lines.sort(key=lambda x: (x[0], x[3]))
    span = f"{first.isoformat()}/{last.isoformat()}"
    base = f"q.bank.{_slug(needle or 'all')}.{direction}.{first.isoformat()}_{last.isoformat()}"
    what = (f"bank lines containing {' or '.join(repr(t) for t in terms)}" if terms else "bank lines")
    method = (f"Sum of {what} dated {first} to {last} in the bank exports read by close.py "
              f"(credit minus debit per line), direction {direction}.")
    money_in = sum((a for _, _, a, _ in lines if a > 0), ZERO)
    money_out = sum((-a for _, _, a, _ in lines if a < 0), ZERO)
    in_refs = [r for _, _, a, r in lines if a > 0]
    out_refs = [r for _, _, a, r in lines if a < 0]
    facts = {}
    if direction in ("in", "any"):
        facts["money_in"] = register(ledger, _fact(f"{base}.in", f"Money in, {what}, {span}", span, money_in, in_refs,
                                                   "query_bank.sum_in", method))
    if direction in ("out", "any"):
        facts["money_out"] = register(ledger, _fact(f"{base}.out", f"Money out, {what}, {span}", span, money_out, out_refs,
                                                    "query_bank.sum_out", method))
    if direction == "any":
        facts["net"] = register(ledger, _fact(f"{base}.net", f"Net movement, {what}, {span}", span, money_in - money_out,
                                              in_refs + out_refs, "query_bank.net", method))
    count = register(ledger, _fact(f"{base}.count", f"Number of {what}, {span}", span, len(lines),
                                   [r for *_, r in lines], "query_bank.count", method, unit="count"))
    covered = (min(c.start for c in closes), max(c.end for c in closes))
    gaps = {} if covered[0] <= first and last <= covered[1] else {
        "cannot_establish": f"Bank lines before {covered[0]} or after {covered[1]} are not in the records; {COVERED}."}
    return {**gaps, "period": span, "direction": direction, "text": needle, "matched_terms": terms,
            "totals": {k: {"id": f["id"], "value": f["value"]} for k, f in facts.items()},
            "count": {"id": count["id"], "value": count["value"]},
            "lines": [{"date": d.isoformat(), "description": t, "amount": float(a), "source": ref} for d, t, a, ref in lines[:40]],
            "lines_truncated": max(0, len(lines) - 40)}


def bank_terms(needle):
    """The text itself plus bank-description aliases for each plain word or phrase in it (tax -> HMRC, rent -> ...)."""
    if not needle:
        return []
    terms = [needle]
    words = needle.split()
    phrases = words + [" ".join(words[i:i + 2]) for i in range(len(words) - 1)] + [needle]
    for phrase in phrases:
        for alias in BANK_TERMS.get(phrase, []):
            if alias not in terms:
                terms.append(alias)
    return terms


# ---------------- tax ----------------
def tax_rows(close=None):
    """One row per payment to (positive) or refund from (negative) HMRC in the quarter's own bank lines."""
    rows = []
    for d, t, a, ref in _bank_lines(_closes(close)):
        desc = t.upper()
        if "HMRC" not in desc:
            continue
        kind = next(label for key, label in TAX_TYPES if key in desc)
        rows.append(dict(month=d.isoformat()[:7], type=kind, amount=-a, refs=[ref], date=d.isoformat(), description=t))
    return rows


def query_tax(group_by="type", period=None, ledger=None, close=None):
    if group_by not in ("type", "month"):
        raise ValueError("group_by must be type or month")
    closes = _closes(close)
    months, missing = _months(closes, period)
    rows = [r for c in closes for r in tax_rows(c) if r["month"] in months and r["month"] in _own_months(c)]
    method = ("Sum of bank payments to HMRC (debits less any HMRC credits) by bank date, read by close.py from the "
              "bank exports; VAT, PAYE and NIC split by the bank description; grouped by " + group_by + ".")
    result = _grouped("tax", group_by, period, None, rows, months, missing, ledger, "tax paid to HMRC", method)
    result["payments"] = [{k: r[k] for k in ("date", "description", "type")} | {"amount": float(r["amount"]),
                          "source": r["refs"][0]} for r in sorted(rows, key=lambda r: r["date"])]
    result["note"] = ("A VAT payment settles the previous VAT quarter's return. PAYE and NIC are the employer's "
                      "monthly payroll taxes. Corporation tax is not paid in these months.")
    return result


# ---------------- discovery and search ----------------
def _group_key(fid):
    parts = re.split(r"[.:]", fid)
    parts = [p for p in parts if not re.fullmatch(r"\d{4}-\d{2}(-\d{2})?|week_\d+", p)]
    return ".".join(parts[:2]) if len(parts) > 1 else parts[0]


def list_fact_groups(facts):
    groups = defaultdict(list)
    for fid in facts:
        groups[_group_key(fid)].append(fid)
    return [{"group": g, "count": len(ids), "examples": [{"id": i, "label": facts[i]["label"]} for i in ids[:3]]}
            for g, ids in sorted(groups.items())]


def expand_words(text):
    words = [w for w in re.findall(r"[a-z0-9]+", str(text).lower()) if len(w) > 2 and w not in STOPWORDS]
    out = list(words)
    for w in words:
        for s in SYNONYMS.get(w, []):
            if s not in out:
                out.append(s)
    return out


def search(facts, query, limit=12):
    """Keyword search over fact ids and labels with synonym expansion; exact words outrank synonyms."""
    words = [w for w in re.findall(r"[a-z0-9]+", str(query).lower()) if len(w) > 2 and w not in STOPWORDS]
    expanded = expand_words(query)
    scored = []
    for fid, f in facts.items():
        if ":bank:" in fid or ".week_" in fid:
            continue
        hay = f"{fid} {f.get('label', '')}".lower().replace("_", " ")
        score = 2 * sum(w in hay for w in words) + sum(w in hay for w in expanded if w not in words)
        if score:
            scored.append((-score, fid))
    return [{"id": fid, "label": facts[fid]["label"], "value": facts[fid]["value"], "unit": facts[fid].get("unit")}
            for _, fid in sorted(scored)[:limit]]


def run_tool(name, args, facts, ledger=None):
    """Dispatch one of TOOLS. Registers derived facts in ledger (defaults to facts)."""
    ledger = facts if ledger is None else ledger
    args = args or {}
    if name == "query_sales":
        return query_sales(args.get("group_by", "channel"), args.get("period"), args.get("filters"), ledger)
    if name == "query_costs":
        return query_costs(args.get("group_by", "supplier"), args.get("period"), args.get("filters"), ledger)
    if name == "query_bank":
        return query_bank(args.get("text", ""), args.get("date_from"), args.get("date_to"), args.get("direction", "any"), ledger)
    if name == "query_tax":
        return query_tax(args.get("group_by", "type"), args.get("period"), ledger)
    if name == "list_fact_groups":
        return list_fact_groups(facts)
    raise KeyError(name)
