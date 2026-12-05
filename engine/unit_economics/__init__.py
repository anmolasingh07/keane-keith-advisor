import re
from collections import Counter
from decimal import Decimal

from pypdf import PdfReader
from pypdf.errors import PdfReadError

from close import Close, day, money, pennies
from engine.base import Fact, Flag


D = Decimal
PERIOD = "2026-09/2026-11"
ROAST_LOSS = D("0.15")
WEIGHT = re.compile(r"(?:(\d+)\s*[x×]\s*)?([\d.]+)\s*(kg|g)\b", re.I)
STRIPE_ORDER = re.compile(r"\border\s*#([a-z0-9-]+)\b", re.I)
GREEN_SUPPLIERS = ("altiplano_coffee_traders_", "bluebell_coffee_imports_", "meridian_green_coffee_")


def _positions(refs):
    return {ref: f"r{index}" for index, ref in enumerate(dict.fromkeys(refs), 1)}


def _ratio(numerator, denominator):
    return f"({' + '.join(numerator)}) / ({' + '.join(denominator)})"


def _green_expression(close, refs, positions):
    costs = []
    weights = []
    for ref in dict.fromkeys(refs):
        path, _, page = close.records[ref]
        if "/bills/" not in path:
            continue
        invoice = positions[ref]
        net = f"{invoice}.net"
        if re.search(r"^Currency\s+USD", page, re.M):
            month = day(re.search(r"^Date\s+(\S+)", page, re.M)[1]).strftime("%Y-%m")
            rate = positions[close.rates[month][1]]
            net = f"pennies({net} / {rate}.usd_per_gbp)"
        costs.append(net)
        weights.append(f"{invoice}.green_kg")
    return _ratio(costs, weights)


def _roast_expression(close, refs, positions):
    return (f'({_green_expression(close, refs, positions)}) / '
            'remaining(percent(fact("unit_economics.roast_weight_loss")))')


def _wire_expression(refs, positions):
    pairs = [(positions[bank], positions[waybill]) for bank, waybill in zip(refs[::2], refs[1::2])]
    return _ratio([f"wire_fee({bank}, {waybill})" for bank, waybill in pairs],
                  [f"{waybill}.gross_kg" for _, waybill in pairs])


def _channel_expressions(close, key, refs, positions, price_ref=None, unpriced=False):
    catalog = positions.get(price_ref)
    if key == "wholesale":
        return f"bacs_fee({positions[refs[0]]}.text)", (
            f'pressmark({catalog}, "PM-1KG-VLV")' if catalog else None)
    if key == "stripe":
        rows = {ref: row for row, ref in close.activity.values() if ref in positions}
        activity = [positions[ref] for ref in dict.fromkeys(refs) if ref in rows]
        orders = [positions[ref] for ref in dict.fromkeys(refs)
                  if ref in rows and rows[ref]["reporting_category"] == "charge"]
        weights = [f"bag_kg({row}.description)" for row in orders]
        fees = f"stripe_fees({', '.join(activity)})"
        packaging = (_ratio([f"bag_cost({row}.description, {catalog})" for row in orders], weights)
                     if catalog and not unpriced else None)
        return _ratio([fees], weights), packaging
    market_days = []
    weights = []
    bags = []
    for entry in close.entries[7]:
        if not entry["label"].startswith("TillPoint fee · "):
            continue
        items = []
        for ref in entry["refs"]:
            if ref not in positions:
                continue
            content = close.records[ref][2]
            row = dict(part.split(": ", 1) for part in content.split("  ·  ") if ": " in part)
            if not {"category", "net_sales", "transaction_id"} <= row.keys():
                continue
            item = positions[ref]
            items.append(item)
            if row["category"] == "Coffee Beans":
                weights.append(f"bag_kg({item}.item) * {item}.qty")
                if catalog:
                    bags.append(f"bag_cost({item}.item, {catalog}) * {item}.qty")
        if items:
            market_days.append(f"market_bean_fee({', '.join(items)})")
    return _ratio(market_days, weights), _ratio(bags, weights) if catalog and not unpriced else None


def _fact(key, label, value, sources, method, unit="GBP/kg"):
    return Fact(id=f"unit_economics.{key}", label=label, period=PERIOD, value=value,
                unit=unit, sources=list(dict.fromkeys(sources)), method=method)


def _flag(key, title, sources, detail):
    return Flag(key=f"unit_economics.{key}", title=title, detail=detail,
                sources=list(dict.fromkeys(sources)), priority="Review", decision="pending")


def _green_cost(close, flags):
    posted = {entry["refs"][0]: entry for entry in close.entries[7]}
    expected = {row[2]: ref for row, ref in close.workbook.get("Green coffee", [])
                if isinstance(row[2], str) and re.match(r"(?:ACT|BCI|MGC)-", row[2])}
    found = set()
    missing = []
    weight = cost = D(0)
    refs = []
    for ref, (path, locator, page) in close.records.items():
        if locator != "page 1" or not path.rsplit("/", 1)[-1].startswith(GREEN_SUPPLIERS):
            continue
        dated = re.search(r"^Date\s+(\d{2}/\d{2}/\d{4})", page, re.M)
        if dated and not close.start <= day(dated[1]) <= close.end:
            continue
        invoice = re.search(r"^Number\s+(\S+)", page, re.M)
        quantities = re.findall(r"^\s+([\d,.]+)\s+kg\s*$", page, re.M)
        if not invoice or len(quantities) != 1 or money(quantities[0]) <= 0 or ref not in posted:
            missing.append(ref)
            continue
        if invoice[1] in found:
            missing.append(ref)
            continue
        found.add(invoice[1])
        entry = posted[ref]
        weight += money(quantities[0])
        cost += entry["amount"]
        refs.extend(r for r in entry["refs"] if r == ref or
                    close.records[r][0].startswith("reference/exchange_rates/"))
    missing.extend(ref for ident, ref in expected.items() if ident not in found)
    if not weight or missing:
        flags.append(_flag("green_coffee_gap", "Green coffee purchase cost incomplete", refs + missing,
                           "Maya: can you provide the missing or unambiguous invoice quantities and costs?"))
        return None
    return cost / weight, refs


def _pressmark(close, flags):
    path = close.root / "price-lists/Pressmark_Price_List_2026_H2.pdf"
    try:
        page = PdfReader(path).pages[0].extract_text()
    except (OSError, PdfReadError, IndexError):
        page = ""
    ref = close.source(path, "page 1", page) if page else None
    bags = {}
    for sku in ("PM-1KG-VLV", "PM-250G-VLV"):
        line = re.search(rf"^{sku}\n([^\n]+)\n\s*£([\d,.]+)", page, re.M)
        if not line:
            continue
        size = WEIGHT.search(line[1])
        lot = re.search(r"\bper ([\d,]+)\b", line[1])
        if size and lot and money(lot[1]) > 0:
            bags[_kg(size)] = money(line[2]) / money(lot[1])
    if len(bags) != 2:
        flags.append(_flag("packaging_gap", "Pressmark bag prices incomplete", [ref] if ref else [],
                           "Maya: can you provide the effective Pressmark price list for both bag sizes?"))
        return None
    return bags, ref


def _kg(match):
    return D(match[2]) / (1000 if match[3].lower() == "g" else 1)


def _packs(description, quantity=1):
    counts = Counter()
    for size in WEIGHT.finditer(description):
        counts[_kg(size)] += int(size[1] or 1) * quantity
    return counts


def _stripe(close, flags):
    packs = Counter()
    refs = []
    missing = set()
    linked_evidence = []
    missing_orders = set()
    included_orders = {}
    unknown_order = False
    activity = {ref: (ident, row) for ident, (row, ref) in close.activity.items()}
    payout_rows = {row["balance_transaction_id"]: (row, ref)
                   for payout in close.payouts for row, ref in payout["rows"]}

    def order_for(ident, row):
        match = STRIPE_ORDER.search(row.get("description") or "")
        if match:
            return match[1].upper(), []
        payout_row, payout_ref = payout_rows.get(ident, ({}, None))
        match = STRIPE_ORDER.search(payout_row.get("description") or "")
        return (match[1].upper(), [payout_ref]) if match else (None, [])

    charges = {entry["refs"][0] for entry in close.entries[6]
               if entry["rule"].startswith("Zero-rated beans; Stripe activity date")}
    for ref, (ident, row) in activity.items():
        if ref not in charges or row["reporting_category"] != "charge":
            continue
        counts = _packs(row.get("description") or "")
        order, order_refs = order_for(ident, row)
        if not counts:
            missing.add(ref)
            linked_evidence.extend(order_refs)
            if order:
                missing_orders.add(order)
            else:
                unknown_order = True
            continue
        if order:
            included_orders[order] = order_refs
        packs.update(counts)
        refs.append(ref)
    fees = D(0)
    for entry in close.entries[7]:
        ref = entry["refs"][0]
        if not entry["label"].startswith("Stripe fee · ") or ref in missing:
            continue
        ident, row = activity[ref]
        if missing and row["reporting_category"] in {"refund", "dispute"}:
            order, order_refs = order_for(ident, row)
            if not order or order in missing_orders or (unknown_order and order not in included_orders):
                linked_evidence.extend([ref, *order_refs])
                continue
            refs.extend(order_refs)
            if unknown_order:
                refs.extend(included_orders[order])
        fees += entry["amount"]
        refs.append(ref)
    unreadable = []
    for issue in close.issues.values():
        if issue["title"] in {"Unreadable Stripe activity", "Payout rows missing from Stripe activity"}:
            unreadable.extend(issue["refs"])
    if missing or unreadable or not packs:
        flags.append(_flag("stripe_weight_gap", "Stripe fee per kg incomplete",
                           sorted(missing) + linked_evidence + unreadable or refs,
                           "Charges without usable weight and their fees are excluded, along with linked "
                           "adjustments and any adjustment fees that could not be separated from the exclusion. "
                           "Maya: can you supply the missing Stripe activity and ordered bag weights?"))
    if unreadable or not packs:
        return None
    return packs, fees, refs


def _market(close, flags):
    packs = Counter()
    fees = D(0)
    refs = []
    missing = []
    for entry in close.entries[7]:
        if not entry["label"].startswith("TillPoint fee · "):
            continue
        card = bean_card = D(0)
        for ref in entry["refs"]:
            content = close.records[ref][2]
            row = dict(part.split(": ", 1) for part in content.split("  ·  ") if ": " in part)
            if not {"category", "net_sales", "transaction_id"} <= row.keys():
                continue  # linked bank settlement
            amount = money(row["net_sales"])
            card += amount
            if row["category"] == "Coffee Beans":
                bean_card += amount
                try:
                    counts = _packs(row.get("item", ""), int(row.get("qty") or 0))
                except ValueError:
                    missing.append(ref)
                    continue
                if not counts or not sum(counts.values()):
                    missing.append(ref)
                packs.update(counts)
        refs.extend(entry["refs"])
        if card > 0:
            fees += entry["amount"] * bean_card / card
    for issue in close.issues.values():
        if issue["title"] == "Unreadable TillPoint row":
            missing.extend(issue["refs"])
    if missing or not packs:
        flags.append(_flag("market_weight_gap", "Market card bean fee per kg incomplete", missing or refs,
                           "Maya: can you provide the missing bean bag sizes and counts on the till?"))
        return None
    return packs, fees, refs


def _export(close, flags):
    waybills = {}
    for ref, (path, _, page) in close.records.items():
        if "/exports/Dashline_Waybill_" not in path:
            continue
        match = re.search(r"^(LCR-\d+)\s+\d+ cartons\s+([\d,.]+) kg\b", page, re.M)
        if match and "Gross Weight" in page:
            waybills[match[1]] = (money(match[2]), ref)
    fee = gross_kg = D(0)
    refs = []
    for _, label, amount, ref in close.bank:
        match = re.fullmatch(r"HALFMOON COFFEE BAR (LCR-\d+) LESS ([\d,.]+) FEE", label, re.I)
        if amount > 0 and match and match[1] in waybills:
            kg, waybill = waybills.pop(match[1])
            fee += money(match[2])
            gross_kg += kg
            refs.extend([ref, waybill])
    flags.append(_flag(
        "export_net_weight_gap", "Exact Halfmoon margin per roasted kg unavailable",
        refs + [ref for _, ref in waybills.values()],
        "Waybills show gross shipping weight, including packaging, not net roasted coffee kg. "
        "Unpaid shipments have no observed wire deduction. Maya: what was the net roasted weight per shipment?",
    ))
    return (fee / gross_kg, refs) if gross_kg > 0 else None


def _channel_facts(close, facts, flags, key, name, data, packaging, roasted, guide, fee_method):
    if data is None:
        return
    packs, fee, refs = data
    kg = sum(size * count for size, count in packs.items())
    per_kg = fee / kg
    fee_expression, _ = _channel_expressions(close, key, refs, _positions(refs))
    facts.append(_fact(f"{key}.fees", f"{name} payment fees per kg", pennies(per_kg), refs,
                       f"calc: pennies({fee_expression}) # {fee_method}"))
    if packaging is None:
        return
    bags, price_ref = packaging
    unpriced = packs.keys() - bags.keys()
    packaging_method = ("Multiply each bag count by its Pressmark ex-VAT contract price; divide by roasted kg. "
                        "Valve bags only; excludes cartons, labels and shipping materials.")
    estimate = ""
    if unpriced:
        flags.append(_flag(f"{key}.packaging_gap", f"{name} bag cost incomplete", refs + [price_ref],
                           "Maya: what is the unit packaging cost for the unpriced bag sizes?"))
        if unpriced != {D(".5")} or D(".25") not in bags:
            return
        bags = {**bags, D(".5"): 2 * bags[D(".25")]}
        packaging_method += (" Model each unpriced 500 g bag as two priced 250 g bags; "
                             "a packing alternative, not a measured 500 g bag cost.")
        estimate = " estimate"
    packaging_cost = sum(bags[size] * count for size, count in packs.items()) / kg
    packaging_refs = refs + [price_ref]
    _, packing = _channel_expressions(close, key, refs, _positions(packaging_refs), price_ref, unpriced)
    facts.append(_fact(f"{key}.packaging", f"{name} bag packaging{estimate} per kg", pennies(packaging_cost),
                       packaging_refs,
                       f"calc: pennies({packing}) # {packaging_method}" if packing else packaging_method))
    if roasted is not None and guide is not None:
        roast_cost, green_refs = roasted
        price, guide_refs = guide
        margin_refs = guide_refs + green_refs + packaging_refs
        positions = _positions(margin_refs)
        fee, packing = _channel_expressions(close, key, refs, positions, price_ref, unpriced)
        roast = _roast_expression(close, green_refs, positions)
        explanation = ("Wholesale guide less unrounded roast-adjusted green coffee cost, valve bags and "
                       "observed channel payment fees per kg. Benchmark, not actual selling price or gross "
                       "profit; excludes roast labour, energy, cartons, freight and overhead. "
                       + packaging_method + " " + fee_method)
        method = (f"calc: pennies(price_kg({positions[guide_refs[0]]}.G) - ({roast}) - ({packing}) - ({fee}))"
                  f" # {explanation}") if packing else explanation
        facts.append(_fact(f"{key}.margin", f"{name} contribution{estimate} per kg at wholesale guide",
                           pennies(price - roast_cost - packaging_cost - per_kg), margin_refs, method))


def build(close: Close) -> tuple[list[Fact], list[Flag]]:
    """Build the open quarter comparison without changing Close's financial inputs."""
    if close.period != "open":
        raise ValueError("Unit economics requires the open quarter")
    facts, flags = [], []
    green = _green_cost(close, flags)
    roasted = None
    if green is not None:
        cost, refs = green
        roasted = cost / (1 - ROAST_LOSS), refs
        positions = _positions(refs)
        facts.extend([
            _fact("green_coffee", "Green coffee purchase cost per green kg", pennies(cost), refs,
                  f"calc: pennies({_green_expression(close, refs, positions)}) # "
                  "Sum posted bills excluding VAT at HMRC invoice-month USD/GBP (round each to pence); "
                  "divide by purchased green kg. No landed freight, FX spreads or stock adjustment."),
            _fact("roast_weight_loss", "Roast weight loss (assumption)", ROAST_LOSS * 100, refs,
                  "Modelling assumption, not measured. Bills evidence starting green weight only; "
                  "replace with measured batch yields when available.", "%"),
            _fact("roasted_coffee", "Green coffee cost per roasted kg", pennies(roasted[0]), refs,
                  f"calc: pennies({_roast_expression(close, refs, positions)}) # "
                  "Unrounded green bill cost per kg divided by (1 minus the 15% roast loss assumption). "
                  "Not a fully loaded roasting cost."),
        ])
    packaging = _pressmark(close, flags)
    priced = [(row[6], ref) for row, ref in close.workbook.get("Cafes", [])
              if isinstance(row[6], str) and re.fullmatch(r"£[\d,.]+/kg", row[6])]
    prices = {money(quote.removesuffix("/kg")) for quote, _ in priced}
    guide = None
    if len(prices) == 1:
        guide_refs = [ref for _, ref in priced]
        guide = prices.pop(), guide_refs
        facts.append(_fact("wholesale_guide", "Wholesale price guide", priced[0][0], guide_refs,
                           "calc: r1.G # Quoted price guide in Cafes, not realised revenue."))
    else:
        flags.append(_flag("price_guide_gap", "No single wholesale price guide", [ref for _, ref in priced],
                           "Maya: which wholesale price guide should be used for the channel comparison?"))
    profile = close.root / "PROFILE.md"
    if profile.is_file():
        line = next(((i, line) for i, line in enumerate(profile.read_text(encoding="utf-8").splitlines(), 1)
                     if "Wholesale to" in line and "Faster Payment or BACS" in line), None)
    else:
        line = None
    if line:
        ref = close.source(profile, f"line {line[0]}", line[1])
        _channel_facts(close, facts, flags, "wholesale", "Wholesale", (Counter({D(1): 1}), D(0), [ref]),
                       packaging, roasted, guide,
                       "Direct Faster Payment/BACS invoices, no card platform in scope. "
                       "General bank fees excluded; benchmark assumes one 1 kg bag per kg.")
    else:
        flags.append(_flag("wholesale_fee_gap", "Wholesale payment route unverified", [],
                           "Maya: what payment platform, if any, processes wholesale sales?"))
    _channel_facts(close, facts, flags, "stripe", "Stripe", _stripe(close, flags), packaging, roasted, guide,
                   "Sum posted Stripe activity fees including adjustment fees, divided by gross ordered kg "
                   "from charge descriptions; omit unweighed charges, their fees and related or "
                   "unattributable adjustments. "
                   "Refunds do not establish returned weight.")
    _channel_facts(close, facts, flags, "market", "Market beans (card only)", _market(close, flags),
                   packaging, roasted, guide,
                   "Allocate each posted TillPoint daily fee to bean card takings by revenue share, then "
                   "divide by card bean kg. Excludes cash and hot drinks, not a whole-market margin.")
    export = _export(close, flags)
    if export is not None:
        fee, refs = export
        facts.append(_fact("export.fees_gross_proxy", "Halfmoon wire deductions per gross shipped kg",
                           pennies(fee), refs, f"calc: pennies({_wire_expression(refs, _positions(refs))}) # "
                           "Divide explicit wire fees for matched paid shipments by "
                           "their waybill gross shipping weight (includes packaging). Not fees per net roasted kg.",
                           "GBP/gross kg"))
        if packaging is not None and roasted is not None and guide is not None:
            bags, price_ref = packaging
            roast_cost, green_refs = roasted
            price, guide_refs = guide
            margin_refs = guide_refs + green_refs + refs + [price_ref]
            positions = _positions(margin_refs)
            roast = _roast_expression(close, green_refs, positions)
            wire = _wire_expression(refs, positions)
            bag = f'pressmark({positions[price_ref]}, "PM-1KG-VLV")'
            facts.append(_fact("export.margin_ceiling_estimate", "Halfmoon contribution ceiling estimate "
                               "at wholesale guide (paid shipments)", pennies(price - roast_cost - bags[D(1)] - fee),
                               margin_refs,
                               f"calc: pennies(price_kg({positions[guide_refs[0]]}.G) - ({roast}) - {bag} - ({wire})) # "
                               "Wholesale guide less roast-adjusted green coffee, one 1 kg bag per kg "
                               "and observed wire fees divided by gross shipped kg. Gross kg overstates "
                               "net coffee kg, so this estimates a ceiling, not an exact margin. "
                               "Excludes cartons, freight, FX spreads and overhead."))
    return facts, flags
