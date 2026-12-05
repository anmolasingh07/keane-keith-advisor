# Larkhall monthly P&L

`engine.pnl.run()` (also available as `build()`) returns `(facts, flags)` for the
open quarter. The module is picked up by `python -m engine`. Pass a shared
`Close` from `engine.base.load_close("open")` when combining modules; the caller
passes the combined results to `engine.base.write_outputs`. This module doesn't
write or overwrite any shared outputs.

Sales use invoice tax points, Stripe activity dates (not payout dates) and market
trading days. Shared expenses are reported by cost type, not allocated to channels.
Channel revenue after directly traced costs is not a fully costed channel margin.

| Month | Sourced revenue | Sourced costs | Provisional result |
| --- | ---: | ---: | ---: |
| September | £34,934.23 | £28,559.41 | £6,374.82 |
| October | £35,798.27 | £35,635.55 | £162.72 |
| November | £40,558.31 | £27,092.22 | £13,466.09 |

Quarter facts (`period` `2026-09/2026-11`) build on the monthly facts and cite
the union of their sources:

| Fact id | Value |
| --- | --- |
| `pnl.quarter.revenue.<channel>` | Sep + Oct + Nov revenue (GBP), for `wholesale`, `stripe`, `market`, `export` and `total` |
| `pnl.quarter.share.<channel>` | Channel quarter revenue as a percentage of the quarter total (`percent`, 2dp) |
| `pnl.quarter.change.<channel>` | November revenue minus September revenue (GBP) |
| `pnl.quarter.growth.<channel>` | That change as a percentage of September revenue (`percent`, 2dp) |

Wholesale is £63,893.00, 57.41% of £111,290.81. Methods use the auditor's
`fact("…")` lookup, so facts that depend on market revenue (market, total and
every share) inherit its auditor flag.

Realized green-coffee FX is recognized on settlement, excluding separately
posted fees. September settlements use the August bills from the worked close.
For September FX, total cost and provisional result, the Fact method identifies
worked-close invoice refs and open-close settlement refs. Resolve them against
both `Close.records` indexes, as the auditor does.
Supplies Online receipts for packing tape, dispatch labels and mailer boxes
are classified as packaging; the reclassification does not change total costs.

The result is provisional. Green coffee and packaging are purchases, not
stock-adjusted COGS. The workbook provides gross wages and loan repayments, but
not employer on-costs or the schedule's interest split. The latter isn't
available as a `Close.records` reference, so interest is flagged and omitted
rather than reported as zero or inferred from a bank debit. Other flagged gaps
include unsupported card spends, insurance accrual, and depreciation.

Bluebell BCI-5512 is booked at £3,600 net. Its supplier PDF shows £720 VAT and
£4,320 payable; the supplier Peppol XML shows zero VAT and £3,600 payable.
The flag cites the PDF, the bank payment and both workbook rows by Close ref.
It names the XML in its detail because Close does not index that file.

Fact methods use the auditor's `calc:` grammar when it can express the
calculation. Market revenue uses Close's hot-drinks VAT rule, whose VAT fraction
is not a field of any cited record; the grammar cannot express this constant.
Market revenue and totals that depend on it retain their documented method but
will be flagged by the auditor until that calculation is supported.

After installing the requirements and extracting the real pack per the root
README, run `python -m unittest engine.pnl.test_pnl`.
