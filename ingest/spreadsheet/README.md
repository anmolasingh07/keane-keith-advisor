# Spreadsheet reader notes

`Larkhall accounts 2026-27.xlsx` is Maya Fernandes's own view, not primary evidence. The reader emits one document for every tab except `Old`; `source.pages` is the one-based tab index. To fit the common document schema, `total` is the relevant numeric tab measure: for Cafes it is monthly kilograms, and for Notes it is the count of populated note rows. These are not monetary totals. `currency` is the workbook's GBP base currency.

## Cafes tab (document `lar-doc-other-spreadsheet-cafes`)

| Cafe | Contact | Email | Terms (days) | Usual monthly kg | Machine rental | Price guide |
| --- | --- | --- | ---: | ---: | --- | --- |
| Pilgrim Coffee House | Owen Griffiths | orders@pilgrimcoffeehouse.test | 30 | 140 | Yes (£95 + VAT) | £19.50/kg |
| Corner Cup | Sonia Patel | hello@cornercup.test | 30 | 72 | Yes (£95 + VAT) | £19.50/kg |
| Little Fern | Tessa Kemp | accounts@littlefern.test | 30 | 64 | Yes (£95 + VAT) | £19.50/kg |
| Bramble & Bean Coffee | Callum Reid | orders@brambleandbean.test | 30 | 82 | Yes (£95 + VAT) | £19.50/kg |
| Tulse Hill Roost | Gemma Osei | hello@tulsehillroost.test | 30 | 68 | Yes (£95 + VAT) | £19.50/kg |
| Camberwell Corner Cafe | Marco Bellini | accounts@camberwellcorner.test | 30 | 60 | Yes (£95 + VAT) | £19.50/kg |
| Larkspur Bakery & Coffee | Freya Lindholm | orders@larkspurbakery.test | 30 | 76 | No | £19.50/kg |
| Brockwell Bench Coffee | Kieran Walsh | cafe@brockwellbench.test | 30 | 58 | No | £19.50/kg |
| Nunhead Steam Cafe | Leila Mansour | hello@nunheadsteam.test | 30 | 54 | No | £19.50/kg |
| Clapham Common Pantry | Alistair Grant | buying@claphampantry.test | 30 | 66 | No | £19.50/kg |
| Stockwell Stove Coffee | Nadia Begum | orders@stockwellstove.test | 30 | 52 | No | £19.50/kg |
| Peckham Rye Press | Rory McIntyre | hello@peckhamryepress.test | 30 | 48 | No | £19.50/kg |
| Herne Hill Kitchen | Imogen Sharpe | accounts@hernehillkitchen.test | 30 | 56 | No | £19.50/kg |
| Tooting Bec Espresso | Rohan Desai | orders@tootingbecespresso.test | 30 | 46 | No | £19.50/kg |

The Cafes tab's rows total 942 kg/month. Explicitly quantified coffee lines in sales-invoice documents `lar-doc-LCR-1201`–`lar-doc-LCR-1276` (excluding `lar-doc-LCR-1247`; 25 invoice files per month) total 866 kg in September, 862 kg in October, and 962 kg in November 2026, an average of 896.67 kg/month. The export rows are billed as `1 lot`, not a quantity in kg, so they are not included in that volume. The tab therefore exceeds the three-month invoice average by 45.33 kg/month. The figures are left unreconciled.

## Bank and other workbook observations

The Bank tab closing balances match the bank CSV closing balances for September, October, and November 2026; each difference is £0.00 (Bank worksheet document `lar-doc-other-spreadsheet-bank`; bank rows `lar-bank-202609-0072`, `lar-bank-202610-0068`, and `lar-bank-202611-0077`).

The Sales tab's gross total formula sums its GBP invoices together with USD export invoices without a currency conversion. The reader preserves that spreadsheet total as written and does not treat this spreadsheet as a source transaction ledger.
