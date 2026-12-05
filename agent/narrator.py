"""Narration agent: turns engine facts into Maya's briefing and answers.

Every number in the text is a {fact:<id>} placeholder filled from out/facts.json, and the
finished text is checked by `validate`, which rejects any number not found in the facts.
If ANTHROPIC_API_KEY is set, Claude rephrases the answer from the same facts; its text goes
through the same validator and the template answer is used if it fails.
"""
import json
import os
import re
import urllib.request
from decimal import Decimal
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "out"
MODEL = os.environ.get("NARRATOR_MODEL", "claude-sonnet-5-5")
MONTHS = "Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec"
PLACEHOLDER = re.compile(r"\{fact:([^}|]+)(\|k)?\}")
NUMBER = re.compile(r"(?<![\w.\-/])-?£?\d[\d,]*(?:\.\d+)?%?(?![\w])")
K_NUMBER = re.compile(r"(?<![\w.\-/])-?£?\d[\d,]*(?:\.\d+)?k(?![\w])")  # short £k references
DATE = re.compile(rf"\b\d{{4}}-\d{{2}}-\d{{2}}\b|\b\d{{1,2}} (?:{MONTHS})[a-z]*(?: \d{{4}})?\b|\b(?:{MONTHS})[a-z]* \d{{4}}\b")


def load_facts(out=OUT):
    path = Path(out) / "facts.json"
    return {f["id"]: f for f in json.loads(path.read_text(encoding="utf-8"))} if path.is_file() else {}


def load_flags(out=OUT):
    path = Path(out) / "flags.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else []


def is_number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def fmt(fact):
    value, unit = fact["value"], fact.get("unit", "")
    if "op" in fact and isinstance(value, (Decimal, int, float)) and not isinstance(value, bool):
        if unit.startswith("GBP"):
            suffix = unit[3:]
            return f"{'-' if value < 0 else ''}£{abs(value):,.2f}{suffix}"
        if unit == "%":
            return f"{value:,.2f}%"
        if unit == "fraction":
            return f"{value * 100:,.2f}%"
        if unit in ("count", "items", "units") and float(value).is_integer():
            return f"{int(value):,} {unit if unit != 'count' else ''}".strip()
        return f"{value:,.2f} {unit}".strip()
    if not is_number(value):
        return str(value)
    if unit == "GBP":
        return f"£{abs(value):,.2f}"
    if unit.startswith("GBP/"):
        return f"£{value:,.2f}/{unit[4:]}"
    if unit == "fraction":
        return f"{value * 100:g}%"
    shown = f"{value:,.2f}".rstrip("0").rstrip(".")
    return f"{shown} {unit}".strip()


def fmt_k(fact):
    """Short reference form for prose: £9.3k (exact value stays in the source drawer)."""
    value = fact["value"]
    if fact.get("unit") == "GBP" and is_number(value) and abs(value) >= 1000:
        return f"£{abs(value) / 1000:,.1f}k"
    if fact.get("unit") == "GBP" and is_number(value):
        return f"£{abs(value):,.0f}"
    return fmt(fact)


def fill(template, facts):
    """Replace {fact:id} with the formatted fact value. Returns (text, cited ids)."""
    cited = []

    def sub(match):
        fact = facts[match[1]]
        cited.append(match[1])
        return fmt_k(fact) if match[2] else fmt(fact)
    return PLACEHOLDER.sub(sub, template), cited


def _norm(token):
    if token.endswith("k"):
        return None
    return round(abs(float(token.replace("£", "").replace(",", "").rstrip("%"))), 2)


def allowed_numbers(facts):
    allowed = set()
    for fact in facts.values():
        value = fact["value"]
        if "op" not in fact and is_number(value):
            allowed |= {round(abs(float(value)), 2), round(abs(float(value)) * 100, 2)}
    return allowed


def validate(text, facts, ledger=None):
    """Return numbers not backed by a fact or a derived ledger value.
    Dates (ISO, '30 Nov 2026', 'Nov 2026') are not figures and are skipped."""
    allowed = allowed_numbers(facts)
    derived = [f for f in facts.values() if "op" in f]
    if ledger is not None:
        derived.extend(ledger.get(row["id"]) for row in ledger.to_list())
    derived_numbers = {_decimal_token(tok) for entry in derived
                       if isinstance(entry["value"], Decimal) or is_number(entry["value"])
                       for tok in NUMBER.findall(fmt(entry))}
    short = {fmt_k(f).lstrip("£") for f in facts.values() if f.get("unit") == "GBP" and is_number(f["value"])}
    stripped = DATE.sub(" ", text)
    out = []
    for tok in K_NUMBER.findall(stripped):
        if tok.lstrip("-").lstrip("£") not in short:
            out.append(tok)
    for tok in NUMBER.findall(stripped):
        bare = tok.lstrip("-").lstrip("£")
        if bare in short and "." not in bare and "," in bare:
            continue
        if _decimal_token(tok) not in derived_numbers and _norm(tok) not in allowed:
            out.append(tok)
    return out


def _decimal_token(token):
    return Decimal(token.replace("£", "").replace(",", "").rstrip("%").rstrip("k") or "0")


def _month_name(period):
    import calendar
    return calendar.month_name[int(period[5:7])] if re.fullmatch(r"\d{4}-\d{2}", period) else period


def _day(iso):
    from datetime import date
    return date.fromisoformat(iso).strftime("%-d %b %Y")


def _months(facts, pattern):
    return [f for f in sorted(facts.values(), key=lambda f: f["period"]) if re.fullmatch(pattern, f["id"])]


def briefing(facts):
    """Maya's Monday briefing: a list of {text, facts} paragraphs."""
    need = ["cash_bridge.opening", "cash_bridge.closing", "cash_bridge.movement", "cash_bridge.total.receipts",
            "cash_bridge.total.payments", "cash_bridge.total.one-offs", "cash_bridge.payments.green-coffee",
            "cash_bridge.one-offs.grinder", "cash_bridge.one-offs.insurance", "cash_bridge.one-offs.vat-q2"]
    if any(k not in facts for k in need):
        return [{"text": "The engine has not produced the cash bridge yet, so there is no briefing to give.",
                 "facts": []}]
    sales = _months(facts, r"pnl\.\d{4}-\d{2}\.revenue\.total")
    paras = []
    if len(sales) >= 2:
        trend = ", then ".join(f"{{fact:{f['id']}}} in {_month_name(f['period'])}" for f in sales)
        paras.append("Sales grew every month this quarter: " + trend + ".")
    paras += [
        "But the bank fell {fact:cash_bridge.movement}, from {fact:cash_bridge.opening} on 31 Aug to "
        "{fact:cash_bridge.closing} on 30 Nov.",
        "Why: money in was {fact:cash_bridge.total.receipts}, but regular payments took "
        "{fact:cash_bridge.total.payments}, and three one-offs took another {fact:cash_bridge.total.one-offs}: "
        "the espresso grinder ({fact:cash_bridge.one-offs.grinder}), a full year of insurance paid upfront "
        "({fact:cash_bridge.one-offs.insurance}) and last quarter's VAT ({fact:cash_bridge.one-offs.vat-q2}).",
        "The biggest single outflow is green coffee at {fact:cash_bridge.payments.green-coffee}. "
        "You pay for beans before the cafés pay you, so growth uses cash before it makes it.",
    ]
    overdue = [f for f in facts.values() if re.fullmatch(r"receivables\.[a-z_]+\.\d{4}-\d{2}-\d{2}\.overdue", f["id"])
               and is_number(f["value"]) and f["value"] > 0]
    overdue.sort(key=lambda f: -f["value"])
    if overdue:
        names = ", ".join(f"{f['label'].split(':')[0]} {{fact:{f['id']}}}" for f in overdue[:3])
        paras.append("Cafés paying late also hold cash back. The largest overdue balances: " + names + ".")
    out = []
    for p in paras:
        text, cited = fill(p, facts)
        out.append({"text": text, "facts": cited})
    return out


def briefing_cards(facts):
    """Maya's briefing as problems first: a headline, three cards, one next step. Numbers are short references."""
    from agent.ask import derived_bridge
    facts.update(derived_bridge(facts))
    need = ["cash_bridge.movement", "derived.green_coffee", "derived.debtors", "cash_bridge.total.one-offs"]
    if any(k not in facts for k in need):
        return None
    overdue = sorted((k for k in facts if re.fullmatch(r"receivables\.[a-z_]+\.\d{4}-\d{2}-\d{2}\.overdue", k)
                      and is_number(facts[k]["value"]) and facts[k]["value"] > 0), key=lambda k: -facts[k]["value"])
    cards = [
        ("🫘", "You pay for beans before cafés pay you",
         ["Green coffee is paid for weeks before the roasted coffee is sold and paid for.",
          "The more you grow, the more cash sits in beans: {fact:derived.green_coffee|k} this quarter."],
         ["derived.green_coffee"]),
        ("🧾", "Cafés are paying you later",
         ["Invoices went out faster than cafés paid them, so cash is stuck with customers ({fact:derived.debtors|k})."]
         + ([f"{facts[overdue[0]]['label'].split(':')[0]} and {facts[overdue[1]]['label'].split(':')[0]} are the furthest behind."]
            if len(overdue) >= 2 else []),
         ["derived.debtors"]),
        ("⚙️", "Three one-off costs that won't repeat",
         ["The espresso grinder, a year of insurance paid upfront, and last quarter's VAT bill.",
          "Together {fact:cash_bridge.total.one-offs|k}. These are not a sign the business is losing money."],
         ["cash_bridge.total.one-offs"]),
    ]
    out = []
    for icon, title, lines, ids in cards:
        filled = [fill(line, facts)[0] for line in lines]
        out.append({"icon": icon, "title": title, "lines": filled, "facts": ids})
    action = None
    if overdue:
        text, cited = fill(f"Ask Fiona to confirm the overdue invoices, then chase {facts[overdue[0]]['label'].split(':')[0]} first "
                           f"({{fact:{overdue[0]}|k}} overdue).", facts)
        action = {"text": text, "facts": cited}
    head, cited = fill("Sales are growing, but your bank is shrinking: down {fact:cash_bridge.movement|k} since the end of August.", facts)
    return {"headline": {"text": head, "facts": cited}, "cards": out, "action": action}


INTENTS = [
    ("steamline", r"steamline|deal|contract|1,?400|new customer|take (it|the)"),
    ("owed", r"owe|overdue|late|debtor|receivable|chase"),
    ("vat", r"\bvat\b|hmrc|tax"),
    ("cash", r"cash|bank|balance|money|down|fell|fall|drop"),
    ("sales", r"sales|revenue|grow|profit"),
]


def _steamline(facts):
    keys = ["scenario.baseline.lowest_balance", "scenario.steamline.lowest_balance", "scenario.steamline.peak_cash_draw",
            "scenario.assumption.volume", "scenario.assumption.customer_terms", "scenario.assumption.price",
            "scenario.steamline.extra_working_capital", "scenario.steamline.lowest_date"]
    if any(k not in facts for k in keys):
        return None
    t = ("Taking Steamline at {fact:scenario.assumption.volume} with payment {fact:scenario.assumption.customer_terms} "
         "after invoice means paying for green coffee and bags weeks before Steamline pays you. At an illustrative "
         "{fact:scenario.assumption.price} the deal ties up as much as {fact:scenario.steamline.peak_cash_draw}. "
         "Your lowest bank balance in the next 13 weeks drops from {fact:scenario.baseline.lowest_balance} to "
         "{fact:scenario.steamline.lowest_balance}, on " + _day(facts["scenario.steamline.lowest_date"]["value"]) + ". ")
    if "scenario.assumption.cash_buffer" in facts and facts["scenario.steamline.extra_working_capital"]["value"]:
        t += ("That is below your minimum cash buffer of {fact:scenario.assumption.cash_buffer} (a month of rent, loan "
              "and payroll), so you would need {fact:scenario.steamline.extra_working_capital} of extra working capital. ")
    else:
        t += "On these numbers you stay above your cash buffer. "
    if "scenario.break_even_price" in facts:
        t += "The deal covers its direct costs at any price above {fact:scenario.break_even_price}. "
    t += ("Before you say yes, Fiona should check the price, because Steamline has not quoted one, and whether "
          "shorter payment terms or a facility are possible.")
    return t


def template_answer(question, facts):
    q = (question or "").lower()
    intent = next((name for name, pat in INTENTS if re.search(pat, q)), None)
    if intent == "steamline":
        t = _steamline(facts)
        if t:
            return fill(t, facts)
    if intent == "owed":
        rows = sorted((f for f in facts.values() if re.fullmatch(r"receivables\.[a-z_]+\.\d{4}-\d{2}-\d{2}\.overdue", f["id"])
                       and is_number(f["value"]) and f["value"] > 0), key=lambda f: -f["value"])
        if rows:
            t = "These cafés are past their payment terms at 30 Nov: " + "; ".join(
                f"{f['label'].split(':')[0]} {{fact:{f['id']}}}" for f in rows) + ". Fiona will confirm before anyone chases."
            return fill(t, facts)
    if intent == "vat":
        return ("Your VAT for the quarter is with Fiona. Your own estimate differs from the draft return, and she "
                "needs to check it before I can give you a figure.", [])
    if intent in ("cash", "sales") or intent is None and not q.strip():
        paras = briefing(facts)
        return " ".join(p["text"] for p in paras), [i for p in paras for i in p["facts"]]
    return ("I can't answer that from this quarter's figures, and I won't guess. I've noted it for Fiona.", [])


def _claude(question, draft, cited, facts):
    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key or not cited:
        return None
    context = "\n".join(f"- {facts[i]['label']}: {fmt(facts[i])}" for i in dict.fromkeys(cited))
    style = (ROOT / "agent" / "STYLE.md")
    system = ("You are Maya's finance manager at Larkhall Coffee. Answer in plain English, under 120 words, "
              "leading with the answer. Use ONLY these figures, written exactly as given, and no other numbers "
              "(no rounding, no arithmetic, no percentages):\n" + context +
              (("\n\nStyle guide:\n" + style.read_text()[:3000]) if style.is_file() else ""))
    body = json.dumps({"model": MODEL, "max_tokens": 400, "system": system,
                       "messages": [{"role": "user", "content": f"{question}\n\nDraft answer to improve:\n{draft}"}]})
    req = urllib.request.Request("https://api.anthropic.com/v1/messages", data=body.encode(), headers={
        "x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return "".join(b.get("text", "") for b in json.load(resp)["content"]).strip()
    except Exception:
        return None


def answer(question, facts=None):
    """Returns {text, facts, source, rejected}. source is 'claude' or 'template'."""
    facts = facts if facts is not None else load_facts()
    text, cited = template_answer(question, facts)
    rejected = []
    llm = _claude(question, text, cited, facts)
    if llm:
        rejected = validate(llm, facts)
        if not rejected:
            return {"text": llm, "facts": list(dict.fromkeys(cited)), "source": "claude", "rejected": []}
    assert not validate(text, facts), validate(text, facts)
    return {"text": text, "facts": list(dict.fromkeys(cited)), "source": "template", "rejected": rejected}
