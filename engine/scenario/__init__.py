"""Steamline what-if: inputs cited from the pack, a weekly cash model, and questions for unknowns.

Roasting capacity, roast weight loss, delivery, labour and energy are not in the data. They are asked,
never guessed: funding is shown across a roast-loss range and excludes the unknown costs, so it is a floor.
"""
import re
from datetime import datetime
from decimal import Decimal

from pypdf import PdfReader

from close import day, money
from engine.base import Fact, Flag, load_close

PERIOD = "2026-12"
STEAMLINE = "this-week/larkhall/email/2026-12-01_1830_fwd_steamline_supply.eml"
GREEN = ("bluebell", "meridian", "altiplano")
PRICE_LIST = "clients/larkhall/price-lists/Pressmark_Price_List_2026_H2.pdf"
QUESTIONS = [
    ("capacity", "Roasting capacity: can the roaster add 1,400 kg a month on top of existing café orders?"),
    ("roast-loss", "Roast weight loss: what % of green weight is lost roasting Arch Rival?"),
    ("delivery", "Delivery: weekly runs to Vauxhall in your own van or by courier, and at what cost?"),
    ("price", "Price: what fixed £/kg would you offer, and can suppliers fix USD prices for 12 months?"),
    ("labour-energy", "Staff and energy: how many extra roasting shifts, and gas/electric per kg?"),
]


def simulate(price, green_cost, roast_loss, supplier_days, customer_days, kg_month=1400, bag=0.182, weeks=30):
    """Weekly cash model. Green coffee bought a week before each delivery and paid `supplier_days` later;
    Steamline pays `customer_days` after each weekly invoice. Returns the peak funding need (a floor)."""
    wk_kg = kg_month * 12 / 52
    cost = wk_kg / (1 - roast_loss) * green_cost + wk_kg * bag
    rev = wk_kg * price
    events = sorted([(7 * w - 7 + supplier_days, -cost) for w in range(weeks)] +
                    [(7 * w + customer_days, rev) for w in range(weeks)])
    bal = peak = 0.0
    for _, amount in events:
        bal += amount
        peak = min(peak, bal)
    return {"peak_funding": round(-peak, 2), "monthly_revenue": round(kg_month * price, 2),
            "monthly_known_cost": round(cost * 52 / 12, 2)}


def _find(close, file):
    return next(k for k, (f, _, _) in close.records.items() if f == file)


def _green(close):
    kg = gbp = usd = Decimal(0)
    refs = []
    for ref, (file, _, text) in list(close.records.items()):
        if not (file.startswith("clients/larkhall/bills/") and any(s in file for s in GREEN)):
            continue
        when = day(re.search(r"^Date\s+(\S+)", text, re.M)[1])
        for q, ccy, price in re.findall(r"^\s*(\d+) kg\s+([£$])([\d.]+)\s*$", text, re.M):
            value = Decimal(q) * Decimal(price)
            if ccy == "$":
                rate, rate_ref = close.rates[when.isoformat()[:7]]
                value /= rate
                usd += value
                refs.append(rate_ref)
            kg += Decimal(q)
            gbp += value
        refs.append(ref)
    return kg, gbp, usd, sorted(set(refs))


def run(close=None):
    close = close or load_close()
    email = _find(close, STEAMLINE)
    text = close.records[email][2]
    kg_month = int(re.search(r"([\d,]+) kg a month", text)[1].replace(",", ""))
    terms = int(re.search(r"(\d+) days from invoice", text)[1])
    reply = re.search(r"by (\d{1,2} \w+)\?", text)[1]
    reply_by = datetime.strptime(f"{reply} 2026", "%d %B %Y").date()
    cafes = [(row, ref) for row, ref in close.workbook["Cafes"][3:] if row[0] and isinstance(row[4], (int, float))]
    book_kg = sum(row[4] for row, _ in cafes)
    big_row, big_ref = max(cafes, key=lambda c: c[0][4])
    price = money(re.search(r"[\d.]+", cafes[0][0][6])[0])
    path = close.data / PRICE_LIST
    page = PdfReader(path).pages[0].extract_text()
    bag_match = re.search(r"(1 kg [^\n]*per 1,000\))\s*£([\d,.]+)", page)
    bag = money(bag_match[2]) / 1000
    bag_ref = close.source(path, "page 1", f"{bag_match[1]} £{bag_match[2]}")
    kg, gbp, usd, green_refs = _green(close)
    green_cost = gbp / kg
    sims = {loss: simulate(float(price), float(green_cost), loss, 30, terms, kg_month, float(bag))["peak_funding"] for loss in (0.0, 0.25)}
    f = lambda key, label, value, unit, refs, method: Fact(id=f"scenario.steamline.{key}", label=label, period=PERIOD,
                                                          value=value, unit=unit, sources=refs, method=method)
    facts = [
        f("kg-per-month", "Steamline volume requested", kg_month, "kg/month", [email], "Stated in Priya's email."),
        f("customer-terms", "Steamline payment terms", terms, "days", [email], "Stated in Priya's email."),
        f("reply-by", "Reply to Steamline by", reply_by.isoformat(), "date", [email], "Stated in Priya's email."),
        f("price-guide", "Current wholesale price guide", price, "GBP/kg", [cafes[0][1]], "Cafes tab price guide; Steamline price not agreed."),
        f("existing-book", "All existing cafés combined", book_kg, "kg/month", [r for _, r in cafes], "Sum of Usual Monthly kg, Cafes tab."),
        f("vs-book", "Steamline volume vs whole existing café book", round(Decimal(kg_month) / Decimal(book_kg), 4), "ratio",
          [email] + [r for _, r in cafes], "1,400 kg ÷ existing café kg."),
        f("biggest-cafe", f"Biggest existing café ({big_row[0]})", big_row[4], "kg/month", [big_ref], "Max Usual Monthly kg, Cafes tab."),
        f("green-cost", "Average green coffee cost Sep–Nov", round(green_cost, 2), "GBP/kg", green_refs,
          f"{kg:,} kg across Bluebell/Meridian/Altiplano bills; USD lines at invoice-month HMRC rate."),
        f("usd-share", "Share of green coffee bought in USD", round(usd / gbp, 4), "ratio", green_refs, "USD-priced lines ÷ all green lines, in GBP."),
        f("bag-cost", "1 kg bag cost", bag, "GBP", [bag_ref], "Pressmark H2 agreed price per 1,000 ÷ 1,000."),
    ]
    for loss, peak in sims.items():
        facts.append(f(f"peak-funding-loss-{int(loss * 100)}", f"Peak cash needed at {int(loss * 100)}% roast loss (floor)",
                       Decimal(str(peak)), "GBP", [email, cafes[0][1], bag_ref] + green_refs,
                       f"ASSUMPTION: {int(loss * 100)}% roast loss, 30-day supplier terms, current price guide. "
                       "Weekly model; excludes delivery, labour and energy (unknown), so it understates funding."))
    flags = [Flag(key="scenario.steamline.decision", title=f"Steamline: reply due {reply_by:%d %b}",
                  detail=f"{kg_month:,} kg/month is {kg_month / book_kg:.0%} of the whole café book, on {terms}-day terms with a "
                         f"12-month fixed price while {usd / gbp:.0%} of green coffee is bought in USD. "
                         "Maya: should we model a counter-offer (shorter terms or price review clause)?",
                  sources=[email], priority="Review", decision="pending")]
    flags += [Flag(key=f"scenario.steamline.ask-{key}", title=f"Ask Maya: {q.split(':')[0]}", detail=f"Maya: {q}",
                   sources=[email], priority="Review", decision="pending") for key, q in QUESTIONS]
    return facts, flags
