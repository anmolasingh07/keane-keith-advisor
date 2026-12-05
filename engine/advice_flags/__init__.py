"""Money Larkhall is losing: supplier bills above agreed prices, and café deliveries never invoiced.

Each finding is a Flag for a human to act on; amounts are Facts citing the records they come from.
"""
import re
from decimal import Decimal
from email import policy
from email.parser import BytesParser

from pypdf import PdfReader

from close import day, money
from engine.base import Fact, Flag, load_close

PERIOD = "2026-09/2026-11"
PRICE_LIST = "clients/larkhall/price-lists/Pressmark_Price_List_2026_H2.pdf"
ITEM = re.compile(r"^(\S[^\n]*\(per 1,000\))\s*\n\s*(\d+) 1000s\s*\n\s*£([\d,.]+)\s*\n\s*(\d+)%", re.M)


def _agreed(close):
    path = close.data / PRICE_LIST
    page = PdfReader(path).pages[0].extract_text()
    prices = {}
    for desc, price in re.findall(r"^\s*([^\n]*\(printed, per 1,000\))\s*£([\d,.]+)", page, re.M):
        key = desc.replace("(printed, ", "(")
        prices[key] = (money(price), close.source(path, "page 1", f"{desc} £{price}"))
    return prices


def overbilling(close):
    agreed = _agreed(close)
    facts, flags = [], []
    for ref, (file, _, text) in list(close.records.items()):
        if not file.startswith("clients/larkhall/bills/pressmark"):
            continue
        ident = re.search(r"^Number\s+(\S+)", text, re.M)[1]
        for desc, qty, price, vat in ITEM.findall(text):
            if desc not in agreed or money(price) <= agreed[desc][0]:
                continue
            good, list_ref = agreed[desc]
            net = (money(price) - good) * int(qty)
            gross = net * (1 + Decimal(vat) / 100)
            facts.append(Fact(id=f"advice_flags.overbilled.{ident}", label=f"{ident} billed above agreed price (inc VAT)",
                              period=PERIOD, value=gross, unit="GBP", sources=[ref, list_ref],
                              method=f"({price} − {good}) × {qty} thousand bags, plus {vat}% VAT."))
            flags.append(Flag(key=f"advice_flags.overbilled.{ident}", title=f"Pressmark {ident} overbilled £{gross:,.2f}",
                              detail=f"{desc} billed at £{price} vs agreed £{good} per 1,000. "
                                     "Fiona: request a credit note before paying the next Pressmark bill?",
                              sources=[ref, list_ref], priority="Review", decision="pending"))
    return facts, flags


def uninvoiced(close, customer="Corner Cup", month=10):
    path = next((close.root / "email").glob("*corner_cup_order.eml"))
    mail = BytesParser(policy=policy.default).parsebytes(path.read_bytes())
    body = mail.get_body(preferencelist=("plain",)).get_content()
    order = close.source(path, "plain-text body", f"{mail['Subject']}\n\n{body}")
    header = close.workbook["Sales"][3][0]
    sales = [(dict(zip(header, row)), ref) for row, ref in close.workbook["Sales"][4:] if row[0]]
    theirs = [(v, ref) for v, ref in sales if v["Customer"] == customer]
    if any(day(v["Date"]).month == month for v, _ in theirs):
        return [], []
    cafe, cafe_ref = next((row, ref) for row, ref in close.workbook["Cafes"] if row[0] == customer)
    price = money(re.search(r"[\d.]+", cafe[6])[0])
    estimate = Decimal(cafe[4]) * price
    refs = [order, cafe_ref] + [ref for _, ref in theirs]
    fact = Fact(id="advice_flags.uninvoiced.corner-cup-oct", label=f"{customer} October delivery not invoiced (estimate)",
                period="2026-10", value=estimate, unit="GBP", sources=refs,
                method=f"ESTIMATE: usual {cafe[4]} kg/month × £{price}/kg price guide, net. No {customer} invoice dated "
                       "October in the Sales tab although the order email asks for a delivery.")
    flag = Flag(key="advice_flags.uninvoiced.corner-cup-oct", title=f"{customer}: October order has no invoice (~£{estimate:,.0f})",
                detail="Order email received, no October invoice in the Sales tab. "
                       "Maya: was it delivered, and how many kg, so Fiona can raise the invoice?",
                sources=refs, priority="Review", decision="pending")
    return [fact], [flag]


def run(close=None):
    close = close or load_close()
    facts, flags = overbilling(close)
    more_facts, more_flags = uninvoiced(close)
    return facts + more_facts, flags + more_flags
