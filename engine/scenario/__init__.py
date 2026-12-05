from openpyxl.utils import get_column_letter

from close import money
from engine.base import Fact, load_close

from .forecast import Drivers, build_facts

__all__ = ["Drivers", "build_facts", "run"]


def run(close=None, *, cash_buffer=None):
    close = close or load_close()
    header = None
    cafes = []
    for row, ref in close.workbook["Cafes"]:
        if {"Cafe Name", "Usual Monthly kg", "Price Guide"}.issubset(row):
            header = tuple(row.index(column) for column in ("Cafe Name", "Usual Monthly kg", "Price Guide"))
        elif header and row[header[0]]:
            if row[header[1]] in (None, ""):
                raise ValueError(f"Missing monthly volume for {row[header[0]]}")
            cafes.append((money(row[header[1]]), row[header[2]], ref))
    if not cafes:
        raise ValueError("No café volumes in the Cafes workbook tab")
    guides = {guide for _, guide, _ in cafes}
    if len(guides) != 1 or not isinstance(guide := next(iter(guides)), str) or not guide.endswith("/kg"):
        raise ValueError("Expected one wholesale price guide in the Cafes workbook tab")
    refs = [ref for _, _, ref in cafes]
    facts = build_facts(close, Drivers(price_per_kg=money(guide.removesuffix("/kg")), cash_buffer=cash_buffer))
    price = next(fact for fact in facts if fact["id"] == "scenario.assumption.price")
    price["sources"].extend(refs)
    guide_column = get_column_letter(header[2] + 1)
    price["method"] = f"calc: price_kg(r2.{guide_column}) # Workbook price guide, not a Steamline quote."
    column = get_column_letter(header[1] + 1)
    facts.append(Fact(
        id="scenario.cafes.kg_per_month", label="Total usual monthly café volume", period=close.end.isoformat(),
        value=sum(kg for kg, _, _ in cafes), unit="kg/month", sources=refs,
        method=f"calc: sum({column}) # Sum Usual Monthly kg for named cafés in the workbook.",
    ))
    return facts, []
