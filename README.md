# Larkhall Advisor: Route Advise, client Larkhall Coffee Roasters.

- **Explain why cash fell while sales grew.** Maya’s briefing follows profit to cash, with figures that open the records behind them.
- **Test the Steamline deal.** Change price, volume or payment terms to see what happens to the 13-week cash forecast.
- **Ask any question and get verified figures where the records support an answer.** Fiona approves flagged advice before it appears in Maya’s briefing.

## Run locally

You’ll need Python 3.10+, Git, the GitHub CLI and unzip:

```sh
git clone https://github.com/anmolasingh07/keane-keith-advisor.git
cd keane-keith-advisor
gh release download v1.0 -R 1337Xcode/alfrd-keane-keith-pack -p kk-larkhall.zip
unzip -q kk-larkhall.zip -d data
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m engine
python -m app
```

Open [http://127.0.0.1:8001](http://127.0.0.1:8001). For model-assisted answers, set `GEMINI_API_KEY` before starting the app. The default provider is Google Gemini (`gemini-2.5-flash`), accessed through Gemini’s OpenAI-compatible endpoint. To use Anthropic Claude instead, set `LLM_PROVIDER=anthropic` and `ANTHROPIC_API_KEY` for an account with credit. No key is required to run the app; the ask box uses checked, rule-based answers if the model is unavailable or its draft fails validation.

For the demo, open a figure in **Briefing** to see its source, try other volumes, prices and payment terms in **Simulation & forecasting** (and ask the advisor chat), then approve a flag in **Approvals** and return to Maya’s briefing to see it there.

## Built today, reused, and mocked

- **Built today:** The Larkhall Close reconciliation workspace; the finance engine (P&L, profit-to-cash bridge, receivables, unit economics, forecasts and audit checks); ingestion readers for messages, payroll, loans and spreadsheets; and the Advisor briefing, approval queue, what-if, source drawer and ask agent.
- **Reused:** Alfrd’s unmodified Larkhall data pack and ideas from its MIT-licensed **Keane & Keith Starter Kit**: common transaction schemas, source-linked IDs and bank-row parsing conventions from `starter/read_bank_a.py`. The starter code is not vendored.
- **Mocked:** The client and all source records are synthetic. Early development stubs in `out/stubs/` are sample extracts of that pack, not the Advisor’s live inputs. The app computes figures from the pack and saves approvals locally. Maya and Fiona are demo views, not authenticated accounts; no email, HMRC filing, or bank or payment action is sent.

**Data attribution:** “Keane & Keith synthetic data, Alfrd” © 2026, [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/), downloaded unmodified from the [v1.0 release](https://github.com/1337Xcode/alfrd-keane-keith-pack/releases/tag/v1.0). The data is not vendored.

## How we built it

| Workstream | Devin sessions | GitHub PRs (merged / total) |
| --- | ---: | ---: |
| Anmol — engine and Close foundation | 12 | 18 / 23 |
| Duc — app and agent | 8 | 11 / 12 |
| Nicolas — ingestion | 1 | 1 / 1 |
| Coordinator and this README | 2 | 1 / 1 |
| **Total** | **23** | **31 / 37** |

The session counts cover the Devin sessions visible in our org, all run from Anmol’s coordinator, **Emmy**, and include Emmy itself and this README session. We can’t see Duc’s or Nicolas’s own tool sessions.

[GitHub PRs](https://github.com/anmolasingh07/keane-keith-advisor/pulls?q=is%3Apr) are counted once each, using author, branch and changed paths to assign the workstream. This snapshot includes open and closed PRs, including the PR for this README.

**Showcase: yes.**

## For Fiona

**Larkhall Close** is Fiona’s local workspace for draft VAT, Stripe payout reconciliation and evidence review. Nothing is sent to HMRC, suppliers or a bank.

### Run the Close workspace

With the same data and environment set up above, run `python app.py`.

Open [http://127.0.0.1:8000](http://127.0.0.1:8000). No API key or model is needed. You can pass `--port`, `--data` (the extracted archive root) and `--db` (the local SQLite path). This is a single-reviewer tool intended for local use, not an authenticated multi-user service.

Requests are accepted for `localhost` and `127.0.0.1` by default. For a trusted preview or proxy, set `ALLOWED_HOSTS` to a comma-separated list of hostnames without ports before starting the app (for example, `ALLOWED_HOSTS=preview.example.test python app.py`). A leading dot, like `.example.test`, allows all subdomains of that suffix; prefer exact hosts unless you trust the entire suffix. This is not authentication; do not expose the workspace publicly.

### Try the workflow

1. In **Sep–Nov 2026**, open **Box 1**, select a sales invoice or Saturday market item, and follow its file/page or file/row link. The source page also provides the original file.
2. In **Jun–Aug 2026 → Payouts**, open **3 July**: £1,920.00 sales, minus £45.00 refunds and £36.40 fees, gives the £1,838.60 bank credit.
3. In **Sep–Nov → This week**, see Maya’s voice-note transcript and the new chat lines. The £300 cash withdrawal links to her float explanation in **Review queue**. The new photos need manual verification. Add a CSV to `data/this-week/larkhall/` and click **Re-scan files**: bank, Stripe and TillPoint files are recognized by normalized headers, not filenames. Unrecognized files or layouts are flagged. The release contains no new Larkhall payout CSV in this folder.
4. In **Review queue**, accept or reject a finding and refresh to see the persisted decision. The Brewline invoice is initially held out; accepting its **tax evidence** adds £53.00 to Box 4 and £265.00 to Box 7. Reopen to undo. No decision changes a bank match, moves money or approves a payment.

### Rules and limits

- **Payouts:** group the Stripe payout report by payout ID; each row must satisfy gross less fee equals net. Match one unused GBP Stripe bank credit for that net amount from the preceding day through three days after the payout date. Review ambiguous, mismatched or unpaired records. Stripe sales use the **activity date**, including signed refunds; an unresolved dispute is not automatically treated as a refund.
- **Market:** use TillPoint item categories, not the blank tax column. Hot drinks are standard-rated (VAT fraction 1/6); beans are zero-rated. Apply the card hot-drinks proportion to cash, using bank deposits or the cash-tin workbook where the deposit is out of view. TillPoint settles next working day less 1.75%; the reference holiday calendar handles 31 August.
- **Invoices:** use tax-point dates and stated VAT on text-extractable invoices and receipts. Convert USD at the pack’s invoice-month HMRC rate; require a corresponding waybill for zero-rated Halfmoon exports. An invoice-number reference links to the bank where present; this is not an accounts receivable or accounts payable aging ledger. Bluebell PDF invoices are counted once, not again from the corresponding UBL copies.
- **Purchases:** do not infer VAT or book a purchase from the cost tracker, card statement, an unprocessed image, or a naked bank payment. Processing fees are shown without an input VAT claim. Box 7 is a supported subset, not a complete expense ledger. Boxes 6 and 7 truncate pence; Box 5 shows the absolute payable or reclaim amount.
- **Evidence is untrusted:** incoming plain-text messages and PDF text stay inert; external links and embedded instructions are not followed. The Bluebell bank-detail request is held for independent verification and cannot change payment instructions. Accept/Reject records a reviewer’s disposition; it does not manufacture missing evidence.
- **Worked validation:** sums independently posted raw sales to the filed Boxes 1, 3 and 6 and matches 13/13 Stripe payouts. All nine filed figures are recomputed from Tom’s signed W2/W3 category rows, without taking totals from the filed return. The independent raw purchase reconstruction is lower than the signed control (Box 4 by £249.27; Box 7 by £9,628), shown explicitly in the app rather than silently filled from the control. The September–November draft does not use these historical control amounts or Maya’s rough VAT estimate.

### Tests

With the data pack extracted as above:

```sh
python -m unittest -v
```
