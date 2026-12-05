import calendar
import re
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal, ROUND_CEILING

from pypdf import PdfReader

from close import Close, day, money, pennies
from engine.base import Fact


D = Decimal
DAY = timedelta(days=1)
WEEKS = 13


@dataclass(frozen=True)
class Drivers:
    price_per_kg: Decimal
    kg_per_month: Decimal | None = None
    payment_days: int | None = None
    roast_loss: Decimal = D(".15")
    cash_buffer: Decimal | None = None


@dataclass(frozen=True)
class Flow:
    date: date
    amount: Decimal
    sources: tuple[str, ...]
    audit_expression: str | None = None


def _find_record(close, predicate):
    matches = [(ref, content) for ref, (name, row, content) in close.records.items()
               if predicate(name, row)]
    if len(matches) != 1:
        raise ValueError(f"Expected one source record; found {len(matches)}")
    return matches[0]


def _invoice_dates(text):
    return tuple(day(re.search(rf"^{label}\s+(\d{{2}}/\d{{2}}/\d{{4}})", text, re.M)[1])
                 for label in ("Date", "Due Date"))


def _business_day(close, date_, direction=1):
    while date_.weekday() >= calendar.SATURDAY or date_ in close.holidays:
        date_ += direction * DAY
    return date_


def _weekday_occurrence(past, year, month):
    first = date(year, month, 1)
    offset = (past.weekday() - first.weekday()) % 7 + ((past.day - 1) // 7) * 7
    return first + offset * DAY


def _fixed_outgoing(title):
    title = title.upper()
    if title.startswith("STOCKWELL ARCHES LTD RENT"):
        return "rent"
    if title.startswith("ALDERWAY BUSINESS FIN"):
        return "loan"
    if title.endswith(" SALARY"):
        return "net_payroll"
    return None


def _baseline(close, history, start, end):
    months = {(d.year, d.month) for d in (start + i * DAY for i in range((end - start).days + 1))}
    tillpoint_sales = {}
    for entry in close.entries[7]:
        label, _, market_date = entry["label"].partition(" · ")
        if label == "TillPoint fee":
            for ref in entry["refs"]:
                if "/bank/" in close.records[ref][0]:
                    tillpoint_sales[ref] = day(market_date), entry["refs"][0]

    usd_bills = {}
    december_rate, rate_ref = close.rates[start.strftime("%Y-%m")]
    for supplier in ("MERIDIAN", "ALTIPLANO"):
        pending = []
        for ref, (name, row, text) in close.records.items():
            if not (name.startswith("clients/larkhall/bills/") and row == "page 1"
                    and supplier.lower() in name and re.search(r"^Currency\s+USD", text, re.M)):
                continue
            issued, due = _invoice_dates(text)
            if issued > close.end or due.strftime("%Y-%m") != start.strftime("%Y-%m"):
                continue
            ident = re.search(r"^Number\s+(\S+)", text, re.M)[1]
            if any(d <= close.end and ident in title for d, title, _, _ in close.bank):
                continue
            total = money(re.search(r"^Total Payable\s+\$([\d,.]+)", text, re.M)[1])
            pending.append(Flow(_business_day(close, due), -pennies(total / december_rate),
                                (ref, rate_ref), "-pennies({0}.gross / {1}.usd_per_gbp)"))
        if pending:
            usd_bills[supplier] = pending

    flows = [flow for pending in usd_bills.values() for flow in pending]
    for year, month in sorted(months):
        last = calendar.monthrange(year, month)[1]
        for past, title, amount, ref in history:
            fixed = _fixed_outgoing(title)
            title = title.upper()
            direct_date = date(year, month, min(past.day, last))
            sources = (ref,)
            if fixed == "rent":
                direct_date = _business_day(close, date(year, month, 1))
            elif fixed == "loan":
                direct_date = _business_day(close, date(year, month, 15))
            elif title == "HMRC PAYE NIC":
                direct_date = _business_day(close, date(year, month, 22))
            elif fixed == "net_payroll":
                direct_date = _business_day(close, date(year, month, last), -1)
            elif title == "MONTHLY ACCOUNT FEE":
                direct_date = date(year, month, last)
            elif title.startswith("TILLPOINT SETTLEMENT"):
                if ref not in tillpoint_sales:
                    raise ValueError(f"Cannot project TillPoint settlement on {past} without a matched market date")
                market_day, market_ref = tillpoint_sales[ref]
                if (market_day.year, market_day.month) != (close.end.year, close.end.month):
                    continue
                projected_market = _weekday_occurrence(market_day, year, month)
                if projected_market.month != month:
                    continue
                direct_date = close.business_day(projected_market)
                sources = (ref, market_ref)
            elif title.startswith(("STRIPE PAYMENTS", "CASH DEPOSIT BRANCH MARKET",
                                  "CARD 1234 BRIXTON MARKET PITCH")):
                direct_date = _weekday_occurrence(past, year, month)
                if direct_date.month != month:
                    continue
            supplier = next((key for key in usd_bills if title.startswith(key)), None)
            if month == start.month and supplier is not None:
                continue
            if start <= direct_date <= end:
                flows.append(Flow(direct_date, amount, sources, "{0}.bank_amount"))
    return flows


def _daily(flows, start, end):
    grouped = defaultdict(list)
    for flow in flows:
        if start <= flow.date <= end:
            grouped[flow.date].append(flow)
    return [grouped[start + i * DAY] for i in range((end - start).days + 1)]


def build_facts(close: Close, drivers: Drivers) -> list[Fact]:
    """Return forecast Facts to be combined with other modules before writing outputs."""
    if close.period != "open":
        raise ValueError("Use the open-period Close for the cash forecast")
    if not drivers.price_per_kg.is_finite() or drivers.price_per_kg <= 0:
        raise ValueError("Price per kg must be positive and finite")
    if not drivers.roast_loss.is_finite() or not 0 <= drivers.roast_loss < 1:
        raise ValueError("Roast loss must be in [0, 1)")
    if drivers.cash_buffer is not None and (not drivers.cash_buffer.is_finite() or drivers.cash_buffer < 0):
        raise ValueError("Cash buffer must be non-negative and finite")

    start = close.end + DAY
    end = start + (7 * WEEKS - 1) * DAY
    period = f"{start}/{end}"
    month_key = close.end.strftime("%Y-%m")
    bank_file = str((close.root / "bank" / f"{month_key}.csv").relative_to(close.data))
    history = [row for row in close.bank if close.records[row[3]][0] == bank_file and row[0] <= close.end]
    if not history or history[-1][0] != close.end:
        raise ValueError("The closing-date bank balance is missing")
    bank_ref = history[-1][3]
    opening = money(re.search(r"(?:^| ·  )balance: ([\d,.-]+)$", close.records[bank_ref][2])[1])
    history_refs = [ref for _, _, _, ref in history]

    offer_ref, offer = _find_record(close, lambda n, loc: n.endswith("_fwd_steamline_supply.eml")
                                   and loc == "plain-text body")
    stated_kg = money(re.search(r"([\d,]+) kg a month", offer)[1])
    stated_days = int(re.search(r"(\d+) days from invoice", offer)[1])
    launch_day, launch_month = re.search(r"from (\d+) ([A-Za-z]+)\.", offer).groups()
    month = list(calendar.month_name).index(launch_month)
    launch = date(start.year + (month < start.month), month, int(launch_day))
    kg = stated_kg if drivers.kg_per_month is None else drivers.kg_per_month
    terms = stated_days if drivers.payment_days is None else drivers.payment_days
    if not kg.is_finite() or kg <= 0 or type(terms) is not int or not 0 <= terms <= 365:
        raise ValueError("Volume must be positive and finite; payment days must be a whole number from 0 to 365")

    green_ref, green = _find_record(close, lambda n, loc: "meridian_green_coffee" in n
                                    and month_key in n and loc == "page 1")
    issued, due = _invoice_dates(green)
    green_terms = (due - issued).days
    green_price = money(re.search(r"^\s*[\d,]+ kg\s*\n\s*\$([\d,.]+)", green, re.M)[1])
    rate, rate_ref = close.rates[start.strftime("%Y-%m")]
    pack_ref, pack = _find_record(close, lambda n, loc: n.endswith("pressmark_packaging_PM-2026-1018.pdf")
                                  and loc == "page 1")
    pack_size, pack_price, vat = re.search(
        r"1 kg Matte Kraft Valve Coffee Bags \(per ([\d,]+)\)\s+\d+ 1000s\s+£([\d,.]+)\s+([\d.]+)%",
        pack).groups()
    bag_cost = money(pack_price) / money(pack_size)
    vat_fraction = money(vat) / 100
    p_issued, p_due = _invoice_dates(pack)
    pack_terms = (p_due - p_issued).days
    fee_amount, fee_ref = next((-amount, ref) for _, title, amount, ref in history
                               if title.upper().startswith("INTL PAY FEE MERIDIAN"))

    facts = []

    def add(id_, label, value, unit, sources, method, when=period):
        facts.append(Fact(id=f"scenario.{id_}", label=label, period=when, value=value,
                          unit=unit, sources=list(dict.fromkeys(sources)), method=method))

    def add_cash(id_, label, value, flows, method, when=period, *, from_opening=False, negate=False):
        sources = list(dict.fromkeys(
            ([bank_ref] if from_opening else []) + [ref for f in flows for ref in f.sources]
        ))
        if (flows or from_opening) and all(f.audit_expression is not None for f in flows):
            names = {ref: f"r{i}" for i, ref in enumerate(sources, 1)}
            terms = ["r1.balance"] if from_opening else []
            terms += [f.audit_expression.format(*(names[r] for r in f.sources)) for f in flows]
            expression = " + ".join(terms)
            if negate:
                expression = f"-({expression})"
            method = f"calc: {expression} # {method}"
        add(id_, label, value, "GBP", sources or [bank_ref], method, when)

    add("opening", "Opening bank balance", opening, "GBP", [bank_ref],
        "bank.month_end_balance", month_key)
    fixed_outgoings = defaultdict(list)
    for _, title, amount, ref in history:
        category = _fixed_outgoing(title)
        if category is not None and amount < 0:
            fixed_outgoings[category].append((amount, ref))
    default_buffer, buffer_refs = D(0), []
    for category, label in (("rent", "Rent"), ("loan", "Loan repayment"), ("net_payroll", "Net payroll")):
        rows = fixed_outgoings[category]
        if not rows:
            raise ValueError(f"No {label.lower()} debit in the {month_key} bank export")
        amount = -sum(amount for amount, _ in rows)
        refs = [ref for _, ref in rows]
        default_buffer += amount
        buffer_refs.extend(refs)
        add(f"assumption.cash_buffer.{category}", f"Monthly fixed outgoings: {label}", amount, "GBP", refs,
            "calc: -sum(bank_amount) # Fixed outgoings from the bank export.", month_key)
    buffer = default_buffer if drivers.cash_buffer is None else drivers.cash_buffer
    add("assumption.cash_buffer", "Minimum cash buffer", buffer, "GBP", buffer_refs,
        "calc: -sum(bank_amount) # One month of bank rent, loan repayment and net payroll."
        if drivers.cash_buffer is None else
        "Scenario input overrides the default; cited bank rows support the default, not the override.")
    add("assumption.horizon", "Forecast length", WEEKS, "weeks", [bank_ref],
        "Model assumption: consecutive seven-day weeks from the day after the closing balance.")
    add("assumption.baseline", "Existing-business cash schedule", "November cash repeated", "text",
        history_refs, "Model assumption: copy November's cash lines monthly (including irregular cash other than "
        "the specified substitutions); rent on first business day, salaries on last business day, loan on next "
        "business day from the 15th and PAYE from the 22nd. Move Stripe and other weekly market flows by weekday "
        "occurrence. For TillPoint, repeat November market dates by Saturday occurrence and settle on the next "
        "working day; do not repeat the receipt from the October market. Other rows keep their day of month, "
        "clipped to month end. Dates use the pack bank-holiday calendar "
        "where a business-day rule applies. No separate debtor, VAT refund, or other balance-sheet recovery "
        "is added; the forecast is an illustrative run rate rather than a reconciled forward ledger.")
    add("assumption.launch", "Steamline first weekly delivery", launch.isoformat(), "date", [offer_ref, rate_ref],
        "calc: next_annual(r1.offer_launch, r2.start_date) # First applicable year from the forecast start month.")
    add("assumption.volume", "Steamline monthly volume", kg, "kg/month", [offer_ref],
        "calc: r1.offer_kg" if drivers.kg_per_month is None else "Scenario input overrides the buyer email.")
    add("assumption.price", "Steamline modeled price", drivers.price_per_kg, "GBP/kg", [offer_ref],
        "Scenario input, held fixed and treated as net of VAT; the cited email asks for a quote, not a price.")
    add("assumption.customer_terms", "Steamline payment terms from invoice", terms, "days", [offer_ref],
        "calc: r1.offer_terms # Calendar days from invoice per buyer email." if drivers.payment_days is None
        else "Scenario input overrides the buyer email; calendar days from invoice.")
    add("assumption.delivery", "Weekly delivery and invoice cadence", "Weekly, invoice and buy at delivery", "text",
        [offer_ref, green_ref, pack_ref], "Model assumption: invoice and buy inputs on delivery day; divide "
        "monthly kg across all occurrences of the delivery weekday; skip dates before launch without catch-up.")
    add("assumption.green_price", "Meridian green coffee price proxy", green_price, "USD/kg", [green_ref],
        "calc: r1.green_price # Meridian unit price as a proxy; the blend's sourcing mix is unconfirmed.")
    add("assumption.green_terms", "Green coffee payment delay", green_terms, "days", [green_ref],
        "calc: days_between(r1.due_date, r1.date) # Calendar days from purchase without lead time.")
    add("assumption.fx", "Projected exchange rate", rate, "USD/GBP", [rate_ref],
        "calc: r1.usd_per_gbp # Hold latest as-of forecast-start HMRC rate flat, not a bank FX quote.")
    add("assumption.roast_loss", "Roast weight loss", drivers.roast_loss, "fraction", [green_ref, offer_ref],
        "Model input; sources identify green input and roasted demand but do not measure roast loss.")
    add("assumption.bank_fee", "USD transfer fee per weekly green purchase", fee_amount, "GBP",
        [fee_ref], "calc: -r1.bank_amount # Assume November Meridian fee repeats on each modeled payment.")
    add("assumption.bag_price", "1 kg packaging cost before VAT", bag_cost, "GBP/bag", [pack_ref],
        "calc: r1.bag_price / r1.bag_size # Use the October invoice and assume one bag per roasted kg.")
    guide_path = close.root / "price-lists/Pressmark_Price_List_2026_H2.pdf"
    guide_page = PdfReader(guide_path).pages[0].extract_text()
    guide_size, guide_price = re.search(r"^PM-1KG-VLV\s*\n[^\n]+per ([\d,]+)\)\s*\n\s*£([\d,.]+)",
                                       guide_page, re.M).groups()
    guide_ref = close.source(guide_path, "page 1", guide_page)
    add("assumption.bag_price_guide", "Pressmark H2 guide price (alternative only)",
        money(guide_price) / money(guide_size) * money(pack_size), f"GBP/{money(pack_size):.0f} bags",
        [guide_ref, pack_ref],
        'calc: pressmark(r1, "PM-1KG-VLV") * r2.bag_size # H2 guide, expressed at the invoice pack size; not used.')
    add("assumption.bag_terms", "Packaging payment delay", pack_terms, "days", [pack_ref],
        "calc: days_between(r1.due_date, r1.date) # Assume the October invoice delay repeats.")
    add("assumption.bag_vat", "Packaging VAT", vat_fraction, "fraction", [pack_ref],
        "calc: r1.vat / r1.net # Include VAT in cash paid but not in the ex-VAT break-even price.")
    add("assumption.exclusions", "Incremental cost scope", "Green, transfer fee and 1 kg bags only", "text",
        [offer_ref, green_ref, pack_ref], "Model assumption: no incremental labor, capacity investment, carton, "
        "delivery, or overhead spend, no VAT charged on roasted beans, and no packaging VAT reclaim modeled.")

    baseline = _baseline(close, history, start, end)
    substitutions = [f for f in baseline if rate_ref in f.sources]
    if substitutions:
        add_cash("assumption.december_bills", "December unpaid USD green bills substituted",
            -sum(f.amount for f in substitutions), substitutions,
            "Replace November bank payments for these suppliers in the December repeat with open November bills "
            "on their stated due dates, rolled forward to a business day and translated at December HMRC rate. "
            "Historical fee rows recur separately.", negate=True)

    first_receipt = launch + terms * DAY
    incremental = []
    model_refs = [offer_ref, green_ref, rate_ref, fee_ref, pack_ref]
    net_cost, volume = D(0), D(0)
    shipment = launch
    while shipment <= max(end, first_receipt):
        weeks = calendar.Calendar().monthdayscalendar(shipment.year, shipment.month)
        count = sum(week[shipment.weekday()] != 0 for week in weeks)
        batch = kg / count
        usd_cost = batch / (1 - drivers.roast_loss) * green_price
        green_cash = pennies(usd_cost / rate) + fee_amount
        bags_cash = pennies(batch * bag_cost * (1 + vat_fraction))
        incremental.extend([
            Flow(shipment + green_terms * DAY, -green_cash, (offer_ref, green_ref, rate_ref, fee_ref)),
            Flow(shipment + pack_terms * DAY, -bags_cash, (offer_ref, pack_ref)),
            Flow(shipment + terms * DAY, pennies(batch * drivers.price_per_kg), (offer_ref,)),
        ])
        if shipment <= end or shipment == launch:
            net_cost += green_cash + pennies(batch * bag_cost)
            volume += batch
        shipment += 7 * DAY

    add("first_receipt_date", "First Steamline customer receipt", first_receipt.isoformat(), "date",
        [offer_ref, rate_ref],
        'calc: add_days(fact("scenario.assumption.launch"), fact("scenario.assumption.customer_terms")) '
        "# A receipt may fall after the forecast ends.")
    upfront = [f for f in incremental if f.date < first_receipt and f.amount < 0]
    add("upfront_spend", "Steamline cash paid before first receipt", -sum((f.amount for f in upfront), D(0)),
        "GBP", [offer_ref, *[s for f in upfront for s in f.sources]],
        "Sum of settled incremental purchase costs before the first modeled customer receipt, even after horizon.")
    add("break_even_price", "Steamline direct-cost break-even price", (net_cost / volume).quantize(
        D(".01"), rounding=ROUND_CEILING), "GBP/kg", model_refs,
        "Sum green coffee, FX fees and bags excluding VAT for deliveries in the window (or first delivery if "
        "launch falls after the window), divided by delivered kg, rounded up to a penny. Contribution break-even, "
        "not a price that cures cash gaps before the first receipt.")

    run_delta, max_draw = D(0), D(0)
    for flows_today in _daily(incremental, start, end):
        run_delta += sum(f.amount for f in flows_today)
        max_draw = max(max_draw, -run_delta)
    add("steamline.peak_cash_draw", "Peak Steamline cash tied up", max_draw, "GBP", model_refs,
        "Greatest drop versus baseline on the same date, ignoring available opening cash.")

    for case, flows in (("baseline", baseline), ("steamline", baseline + incremental)):
        balance = opening
        low, low_date = None, start
        cumulative, week_flows = [], []
        for i, flows_today in enumerate(_daily(flows, start, end)):
            asof = start + i * DAY
            cumulative.extend(flows_today)
            week_flows.extend(flows_today)
            balance += sum(f.amount for f in flows_today)
            if low is None or balance < low:
                low, low_date = balance, asof
            if (i + 1) % 7 == 0:
                week = (i + 1) // 7
                when = f"{asof - 6 * DAY}/{asof}"
                for label, sign in (("receipts", 1), ("payments", -1)):
                    subset = [f for f in week_flows if f.amount * sign > 0]
                    add_cash(f"{case}.week_{week:02}.{label}", f"{case.title()} weekly {label}",
                             sign * sum(f.amount for f in subset), subset,
                             f"Sum of projected cash {label}.", when, negate=sign == -1)
                add_cash(f"{case}.week_{week:02}.closing", f"{case.title()} weekly closing balance",
                         balance, cumulative, "Opening balance plus cumulative dated cash flows.", when,
                         from_opening=True)
                week_flows = []
        comparison_refs = [bank_ref, *[s for f in cumulative for s in f.sources]]
        if case == "steamline":
            comparison_refs.append(offer_ref)
        add(f"{case}.lowest_balance", f"{case.title()} lowest daily closing balance", low, "GBP",
            comparison_refs, "Minimum end-of-day balance across the forecast, after same-day inflows and outflows.")
        add(f"{case}.lowest_date", f"{case.title()} date of lowest balance", low_date.isoformat(), "date",
            comparison_refs, "First date attaining the minimum end-of-day balance across the forecast.")
        add(f"{case}.extra_working_capital", f"{case.title()} working capital needed to meet the cash buffer",
            max(D(0), buffer - low), "GBP", buffer_refs + comparison_refs,
            f'calc: positive(fact("scenario.assumption.cash_buffer") - fact("scenario.{case}.lowest_balance")) '
            "# Extra funding needed to keep the lowest daily balance at or above the buffer.")
        if case == "steamline":
            add("steamline.total_funding_gap", "Total Steamline-case cash shortfall", max(D(0), -low), "GBP",
                comparison_refs, 'calc: positive(-fact("scenario.steamline.lowest_balance")) '
                "# Cash shortfall against zero, separate from the buffer requirement.")
    return facts
