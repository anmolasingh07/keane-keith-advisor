# Larkhall Advisor: a finance director in Maya's pocket, checked by her accountant

Route: Advise, aiming for Level 3
Clients: Larkhall Coffee Roasters
What it does: answers Maya's two real questions ("Sales are up but the bank keeps going down. Why?" and "Can I take the Steamline deal?") from her raw files. It speaks first when the month closes, and every answer goes to Fiona for approval before Maya sees it.
Already existed before 10:00: nothing. Built today on the Keane & Keith pack and the Python standard library, plus `pdfplumber` and the Anthropic SDK.
Showcase: yes

## Why this fills a gap in ALFRD

ALFRD already explains the past: every journal entry walks back to the document behind it. The founder's question on its homepage, *"Ask where cash is and get an answer"*, needs the forward-looking half, which ALFRD says is still to build: *"the model of how a business runs underneath [the journals]"*.

This build is that layer, built on ALFRD's own rules:

| ALFRD principle | Here |
| --- | --- |
| Nothing exists without the layer beneath it | Every figure is a `Fact` with its source rows (file and row, or PDF page and line). Click "source" and the raw line opens. |
| Where the evidence won't carry it, it asks | Facts are `observed`, `computed`, `assumed` or `unknown`. Unknowns (roasting capacity, extra staff, delivery cost) become questions for Maya, never numbers. |
| A qualified person approves it before it counts | Nothing reaches Maya until Fiona approves it. Approvals, rejections and the actions she ticks go to `data/approvals.jsonl`. |
| Learning from confirmed treatments | When Fiona or Maya answer a question (e.g. roast yield), that driver changes from `assumed` to `observed` and every answer updates. |

The buyer is the practice, not Maya: Keane & Keith sell advisory work to clients they already keep the books for (the Fathom and Syft model).

## How it works

```
raw files ──► readers (sources.py) ──► drivers with evidence (model.py) ──► cash engine (engine.py)
   bank CSV, invoice/bill PDFs,           customers, kg, £/kg, payment        weekly forecast; any question
   Stripe, TillPoint, waybills,           terms, green cost, FX, roast        = a change to one driver
   remittances, emails, voice notes       yield, running costs                 or a deal on top
                                                     │
                                                     ▼
                     advice: the change, the cause, the action (insights.py)
                                                     │
                     narrator.py: template text ──► Claude may reword it ──► number guard
                     (any number not in the computed draft = rewrite rejected)
                                                     │
                                                     ▼
                     Fiona's review queue ──► approve / edit / reject ──► Maya's chat + decision log
```

**Code does the maths. The LLM only explains it.** `narrator.number_guard()` pulls every number out of Claude's rewrite and rejects it if any number is not in the computed draft. Rounding £9,299 to "about £9,300" counts as a rejection.

## What it found in Larkhall's books

- **Why the bank is falling.** From 1 September to 30 November, trading made about £27,064 of cash. About £18,267 of it is sitting in the arch as green coffee bought for Christmas and not yet roasted and sold (7,278 kg bought against 4,023 kg roasted and sold). The rest of the £9,299 drop is the August green coffee bills paid in September, the £4,800 grinder, the annual insurance and summer VAT. The bridge reconciles to the penny, and a test checks it.
- **The Steamline deal.** At 1,400 kg a month Steamline would roughly double her volume. On 60-day terms it ties up about £18,657 of cash at its worst (early March 2027); on 30-day terms about £5,646. A 10% rise in the dollar cuts the margin from £7.43/kg to £6.56/kg at a £17.50/kg price. Roasting capacity, staff and delivery are unknown, and the agent asks rather than guesses.
- **For Fiona before Maya** (Level 3):
  - The Bluebell "new bank details" email comes from `bluebell-coffee.test`, while every real Bluebell invoice comes from `bluebellcoffee.test`. That's phishing aimed at BCI-5549, due 9 December.
  - Market hot drinks have been booked as zero-rated, so about £828 of output VAT is missing from Sep to Nov card takings alone.
  - Bluebell charged 20% VAT on zero-rated green coffee (BCI-5512).
  - £5,038.40 of café invoices are overdue, including two from Corner Cup.
- **Takes in this week without a code change.** Maya's 2 December voice-note transcript explains the £300 cash withdrawal (the stall float), and the bridge cites it.

## Run it

```bash
pip install pdfplumber anthropic
export KK_PACK=/path/to/alfrd-keane-keith-pack   # defaults to data/pack (see CONTRACT.md)
python -m cfo.server                              # http://localhost:8765
python cli.py why                                 # or: changed | steamline --price 17.5 --terms 30 | findings
python -m pytest -q                               # the trust guarantees, as tests
```

Without Anthropic credentials the computed draft is sent as written (the UI says so). With `ANTHROPIC_API_KEY` set, Claude (`claude-opus-5-5`) words it more warmly, and the number guard still applies.

## What is assumed, and what is not real yet

- Roast yield is assumed to be 0.84 (typical). Nothing in the pack says what Maya's roaster loses, so the agent asks her.
- The forecast carries Sep to Nov averages forward, with no December seasonality. It excludes Maya's own pay and corporation tax, which the answer states.
- "Sending" to Maya is the in-app chat. Real WhatsApp delivery is not wired up.
