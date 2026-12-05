# Cash forecast and Steamline

`build_facts(load_close("open"), Drivers(price_per_kg=Decimal("19.50")))` from
`engine.scenario` returns the module's Facts. The shown price is an example
input, not a Steamline quote. Optional `kg_per_month` and `payment_days`
override the offer terms; `roast_loss` is a model input. Pass all engine
modules' results together to `engine.base.write_outputs`; this module does
not write or replace the shared files on its own.

`python -m engine` calls `run(close)` with the shared Close. This entry point
uses the Cafes workbook's wholesale price guide as the illustrative price
input and also emits the cafés' combined usual monthly kg.

The base case repeats November bank cash with dated replacements for the
known December Meridian and Altiplano USD bills. It is a cash run-rate
estimate, not an invoice-by-invoice business forecast. The Steamline case
orders inputs and invoices on each weekly delivery date and counts payment
on the stated due date; the first partial month is prorated by delivery
days. Each named assumption is also emitted as a source-cited Fact. The
minimum is the lowest **daily close**, not an intraday balance or the lowest
weekly close.

Each case reports the funding needed to keep its lowest daily close above
the minimum cash buffer. The default buffer is one month's rent, loan
repayment and net payroll from the November bank file. Override it with
`Drivers(cash_buffer=...)` or `run(close, cash_buffer=...)`. Peak cash draw
reports the reduction in cash versus baseline separately.
Break-even is the minimum direct-cost price per kg before VAT, not a price
that prevents a cash shortfall before the first payment or accounts for
unmodeled capacity costs.

Opening cash, cash totals derived from auditable transactions, FX, wire
fee and packaging VAT use the auditor's documented methods. The current
grammar cannot recompute model inputs, dates and unit prices extracted
from prose or invoice line items, or minimums and scenario cash flows
that depend on allocating and scheduling those inputs. Their methods
explain the calculation for manual review rather than claiming an
independent audit.
