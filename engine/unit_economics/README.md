# Unit economics

`engine.unit_economics.build(load_close("open"))` returns `(facts, flags)` to
the engine runner. Combine the results with other modules before calling
`engine.base.write_outputs`. This module does not write shared output files.

- The green-coffee basis is purchase-weighted, using Close's ex-VAT invoice
  amounts at the invoice-month HMRC rates. The **15% roast weight loss** is a
  modelling assumption, not a measured yield. The result excludes labour,
  power, inventory changes, freight, and FX spreads.
- The margin is a contribution benchmark at the Cafes tab's wholesale guide,
  not the profit earned or the selling price of every channel. It deducts
  valve bags and payment fees, not cartons, labels, or other overhead.
  The guide Fact preserves the literal workbook quote so the auditor can
  compare it directly; the calculations use its numeric GBP/kg amount.
- Wholesale is direct BACS/Faster Payment and assumes one 1 kg bag per kg.
  Monthly wholesale volume Facts use the kg line items on posted café
  invoices by invoice date, not the Cafes sheet's usual monthly estimates.
  Stripe uses posted activity fees and gross ordered kg; its alternative bag
  scenario substitutes two priced 250 g bags for each unpriced 500 g bag.
  Market uses card payment fees allocated to bagged beans only; there is no
  reliable cash or hot-drink bean weight denominator.
- Halfmoon's observed wire deductions can be normalized by waybill gross
  weight for paid shipments. The resulting margin is a ceiling estimate
  before freight—not an exact export contribution per roasted kg. The flag
  requests net coffee weights rather than treating cartons as beans.

The shared Close does not index the Pressmark price list or client profile
itself. During `build`, the module adds just those evidence locators using
`Close.source` so downstream consumers can resolve their refs in the same
Close; it does not modify any financial inputs or existing evidence. A
consumer creating a fresh Close must run the engine build to index these
additional source refs.

The auditor's current calculator can check the guide cell but cannot
recompute the other Facts. They require quantity or price extraction from
PDFs and transaction descriptions, channel fee allocation or classification,
or an explicit assumption. Their methods describe those operations rather
than presenting an unrelated auditable calculation.

With the Larkhall pack extracted, run
`python -m unittest engine.unit_economics.test_unit_economics`.
