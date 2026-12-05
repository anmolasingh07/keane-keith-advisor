# Cafe receivables

Call `from engine.receivables import build_receivables` and then `facts, flags = build_receivables()` for the September–November Close snapshot at 30 November 2026. A combined engine runner can also pass its existing `Close` and send the returned results to `engine.base.write_outputs` alongside the other modules' results.

The snapshot matches gross invoices from the Close period to positive bank credits through period end. It excludes opening balances and receipts for invoices from earlier periods. A bank credit with one invoice reference is applied up to that invoice's balance; a named cafe remittance without a reference is allocated only when exactly one combination of that cafe's open balances matches the credit. Unmatched credits do not reduce receivables, and short payments leave the difference open. The module does not book credit adjustments.

The age is measured from invoice date, and overdue means an open balance after invoice date plus that cafe's terms from the workbook's **Cafes** tab. An invoice due on the snapshot date is not overdue. Sources are keys in the supplied Close's records.

On the Larkhall pack, monetary methods use the auditor's `calc:` expressions. Oldest-open age uses `days: <as_of date> - rN.date`, where `rN` points to the oldest open invoice in `sources`. The auditor checks the arithmetic on the selected rows, not the invoice matching or the due-date comparison.

Run with the pack set up per the repository README: `python -m unittest engine.receivables.test_receivables`.
