# Fact auditor

From the repository root, after installing the requirements and extracting the
data pack per the root README:

```sh
python -m engine.auditor
```

The CLI reads `out/facts.json` (or `out/stubs/facts.json` when the main file
is absent), replaces only auditor-owned entries in `out/flags.json`, and leaves
the fact input untouched. It exits 0 for a clean audit, 1 for flagged facts,
and 2 for invalid or unavailable inputs. Use `--data` or `--out` to override
the directories.

## Recomputable methods

The engine contract does not prescribe a `method` grammar. Producers can use
these methods without changing the Fact schema:

| Method | Source refs |
| --- | --- |
| `bank.month_end_balance` | One ref to the final row of the month’s bank export; `period` must be `YYYY-MM`. |
| `calc: sum(bank_amount)` | Bank CSV rows; the auditor computes credit minus debit from each cited row. |
| `calc: sum(gross)` | CSV rows with a `gross` field, such as already selected Stripe activity rows. |
| `calc: pennies(r1.net / r2.usd_per_gbp)` | A PDF invoice page and the matching monthly exchange rate CSV row. |
| `calc: r1.C` | Column C of the cited Excel worksheet row. |
| `days: 2026-11-30 - r3.date` | The third cited ref must have an invoice date; the result is an exact whole number of days. |
| `assumption: r1.price_per_kg` | Raw evidence declaring the input, e.g. a JSON object referenced by an ingest record; the declaration must match exactly. |
| `calc: market_net(r1, r2, r3)` | One market day's TillPoint item rows and, if present, its cash-deposit bank row or Market workbook row. |

`r1`, `r2`, etc. address refs in `sources` in order. CSV headers are
normalized to lowercase underscore-separated names; PDFs expose unambiguous
labelled invoice fields (`net`, `vat`, `gross`, `date`, `currency`, `number`).
The calculator supports `+`, `-`, `*`, `/`, `abs(x)`, `min(x, ...)`,
`max(x, ...)`, `pennies(x)` (round half up), `ceil_penny(x)`,
`sum(field)` across all cited rows, `count()` of cited rows, `positive(x)`
(floor at zero), `zero()`, and `remaining(x)` (one minus a fraction).
`market_net(...)` apportions cash using the card hot-drinks share, rounds
that share to pence, and subtracts one sixth of gross hot-drinks sales
rounded to pence. The cash-tin row must name the market and match its day;
the Brixton bank deposit must match its expected bank date. TillPoint rows
without Location must come from a single Larkhall export; incoming Larkhall exports
can cite the main Larkhall statement or cash-tin workbook. Use one call per
market day in totals, e.g.
`calc: market_net(r1, r2) + market_net(r3, r4) - r5.bank_amount`.

### Cash bridge

| Purpose | Example method |
| --- | --- |
| Market sales net of VAT / output VAT | `calc: market_net(r1, r2, r3)` / `calc: market_vat(r1, r2, r3)`. Cite the same TillPoint rows plus their cash source for each market day. |
| TillPoint processing fees | `calc: market_fee(r1, r2)` (1.75% of the cited day's card takings, rounded to pence; TillPoint rows only). |
| VAT accrual | `calc: market_vat(r1, r2) + r3.vat - r4.vat` (add output VAT and subtract input VAT; convert USD amounts using the applicable cited rate if needed). |
| VAT paid or no payments | `bank.vat_paid`. Cite a row from the named month's bank CSV; the auditor scans that entire statement for signed HMRC VAT debits. |
| Fee embedded in a bank description | `calc: -r1.fx_fee` for a fee outflow, or `calc: r1.bank_amount + r1.fx_fee` for the settlement before the deduction. |
| Loan split | `calc: loan_interest("2026-09", r1, r2)` or `calc: loan_capital("2026-09", r1, r2)`. Cite the month's bank repayments and the Alderway PDF schedule page; both results are signed outflows. |

### Unit economics

| Purpose | Example method |
| --- | --- |
| Invoice weight or a packed order | `calc: r1.green_kg` on a uniquely stated invoice line; `calc: bag_kg(r1.description)` or `calc: bag_kg(r1.item) * r1.qty` on Stripe/TillPoint rows. |
| Pressmark price per bag | `calc: pressmark(r1, "PM-1KG-VLV")` or `calc: pressmark(r1, "PM-250G-VLV")` on the price-list page. |
| Packaging across orders | `calc: bag_cost(r1.description, r2)`. For a declared 500 g proxy, use `calc: bag_cost(r1.description, r2, fact("model.packaging_proxy"))` and a checked assumption with declared value `"2x250g"`; it is not a sourced 500 g price. |
| Payment fees | `calc: stripe_fees(r1, r2) / bag_kg(r1.description)` to allocate verified source fees over weighed orders; pass only selected activity rows to `stripe_fees`, not payout duplicates. `calc: market_bean_fee(r1, r2)` allocates a day's rounded TillPoint card fee by coffee-bean card revenue share. |
| Bank transfers and export wires | `calc: bacs_fee(r1.text)` confirms the wholesale profile's direct payment route (excludes general bank fees). `calc: wire_fee(r1, r2) / r2.gross_kg` matches a bank receipt and waybill by invoice number; gross shipped kilograms are not net coffee kilograms. |
| Roast loss / contribution | `assumption: r1.roast_loss_percent` checks an explicitly declared percentage. Use `remaining(percent(fact("model.roast_loss")))` as the roast yield and `price_kg(r1.G)` to parse the quoted Cafes price for arithmetic. |

The auditor also resolves stable Close-style refs for the Alderway loan
schedule, Pressmark price list and Larkhall profile when producers cite
those files directly.

### Scenario inputs and derived results

| Purpose | Example method |
| --- | --- |
| Declared model input | `assumption: r1.roast_loss`. The raw file must declare that value explicitly. A buyer email requesting a quote does not declare the modeled price. |
| Observed offer volume or terms | `calc: r1.offer_kg` or `calc: r1.offer_terms` on the Steamline email. |
| Launch in the first applicable year | `calc: next_annual(r1.offer_launch, date("2026-12-01"))` on the buyer email. |
| Green coffee and bag prices | `calc: r1.green_price` on the USD invoice, or `calc: r1.bag_price / r1.bag_size` on the packaging invoice. |
| Supplier delay | `calc: days_between(r1.due_date, r1.date)` on the supplier invoice. |
| First receipt | `calc: add_days(fact("scenario.assumption.launch"), fact("scenario.assumption.customer_terms"))`. |
| Minimum closing balance or its first date | `calc: cash_min(fact("scenario.opening"), date("2026-12-01"), date("2027-03-01"), flow(fact("payment.date"), -fact("payment.amount")))`; use the same arguments with `cash_min_date` for the date. Supply every relevant dated flow. |
| Positive receipts, positive outflows, or closing balance | `calc: cash_in(date("2026-12-01"), date("2026-12-07"), flow(r1.date, r1.gross))`; `cash_out(start, end, ...)` sums the magnitude of negative flows. `cash_delta(opening, start, end, ...)` adds signed flows to opening. Windows are inclusive; same-day changes count together for daily closing balances. |
| Peak draw or funding gap | `calc: positive(-fact("scenario.steamline.lowest_balance"))`; for peak draw compute the minimum of incremental flows with opening `zero()`. For extra working capital, subtract baseline gap and floor the result with `positive(...)`. |
| Break-even price | `calc: ceil_penny(fact("scenario.direct_cost") / fact("scenario.delivered_kg"))`. The referenced numerator and denominator must themselves audit. Use `month_weekday_count(date(...))` for batches per month on the given date's weekday. |

`iso_date(r1.created)` reads the calendar date of a source timestamp without
changing its time zone. `fact("id")` uses an independently verified result
from the same facts array; list that dependency's raw refs in the calling
Fact's `sources` too. Derived scenario outputs require replayable schedules
expressed as dated flows and verified inputs, not prose or the reported
forecast output as its own evidence. An expression can end with a
Python-style `# explanation`. The auditor never executes method strings as
code or accepts arbitrary numeric literals as calculated results.
`date(...)` and `zero()` must match a date or explicit numeric zero in a
cited field, including inside a larger calculation. Use a cited field
directly or `assumption: rN.field` for a declared model input. Multiple refs resolving to the same
raw file and locator are flagged before any arithmetic runs.

The auditor uses Close only as a location index and opens the actual
raw file/row, sheet row, or PDF page itself. It uses optional
`out/records.jsonl` only to locate sources not indexed by Close. It verifies
the calculation from the refs supplied, not whether a producer cited every
eligible row in the pack. Missing refs, unreadable sources and unrecognized
methods (including ambiguous prose) are flagged, not skipped. A GBP result
may differ by at most one penny; non-GBP results are compared exactly.
