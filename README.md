# AP invoice automation

Supplier invoices in, DATEV bookings out.

An accounts payable pipeline: it reads supplier invoices and till receipts (PDFs or phone photos,
in German, Italian or English) with an LLM and checks each one against its purchase order and the
goods actually received (a three-way match). Anything unusual
goes to a person to approve, and approved invoices are exported as a DATEV Buchungsstapel that a
German tax advisor can import.

[![CI](https://github.com/imehdi79/ap-invoice-automation/actions/workflows/ci.yml/badge.svg)](https://github.com/imehdi79/ap-invoice-automation/actions/workflows/ci.yml)

```mermaid
flowchart LR
  U[PDF or photo upload] -->|job: extract| X[Extractor<br/>Claude, OpenAI or offline rules]
  X -->|job: match| M{Three-way match<br/>order + goods receipt}
  M -->|no exceptions| R[ready]
  M -->|exceptions| N[needs review]
  R --> A[approve]
  N -->|with a written reason| A
  N --> J[reject]
  A --> D[DATEV export<br/>EXTF Buchungsstapel]
  G[goods receipt] -.->|match again| M
```

## What it does

- **Reads the invoice.** The model gets the PDF or the photo itself and has to answer in a fixed
  schema: invoice number, dates, supplier, VAT ID, IBAN, purchase order, lines and totals. It
  records what is printed and never does arithmetic: receipt prices printed with VAT are turned
  into net amounts in code, and any field the model could not read with certainty sends the
  invoice to a person instead of being booked on a guess. Claude and OpenAI share one schema and
  one prompt, so the provider is a setting. An offline rules extractor reads the sample layouts,
  so everything runs without an API key.
- **Counts what it costs.** Every extraction stores its model, tokens, estimated cost in USD and
  latency, and `GET /metrics/extraction` sums them up: cost per document, p50 and p95 latency, and
  the share of documents sent to review.
- **Matches it.** The invoice is compared with its purchase order (what was ordered, at what price)
  and the goods receipts (what arrived). Unknown supplier, duplicate invoice number, price above
  the order, VAT rate that differs, goods not received yet, totals that do not add up, an IBAN
  with a bad checksum: each becomes an exception with a message written for the person reviewing.
- **Proposes the booking.** Expense account from the order line, the supplier's creditor account,
  and the DATEV tax key: 9 for 19% input tax, 8 for 7%, none for automatic accounts such as 3400.
- **Waits for a person.** A clean invoice is approved in one step. An invoice with exceptions needs
  a written reason, and some exceptions cannot be approved at all. Whoever uploaded an invoice
  cannot approve it, and every approver has a limit.
- **Exports to DATEV.** Approved invoices become one Buchungsstapel per period, each invoice in
  exactly one file.

## Try it

```bash
docker compose up -d --build --wait     # Postgres, the extractor and the API with demo data
cd api && pnpm install && pnpm demo     # uploads the sample invoices and walks them through
```

The demo uploads seven sample invoices from `evals/invoices/`, approves and rejects them the way a
small accounting team would, and prints the DATEV file:

```text
After extraction and the three-way match:
  inv-01-lindner-clean.pdf           ready         -
  inv-02-lindner-boards.pdf          needs_review  QUANTITY_NOT_RECEIVED
  inv-03-lindner-copy.pdf            needs_review  DUPLICATE_INVOICE
  inv-04-kontor-toner.pdf            needs_review  PRICE_VARIANCE
  inv-06-polarbyte-services.pdf      ready         -
  inv-07-polarbyte-call-out.pdf      needs_review  NO_PO_REFERENCE
  inv-08-brandt-unknown.pdf          needs_review  SUPPLIER_UNKNOWN, NO_PO_REFERENCE

ben approves the two clean invoices.
anna books the missing 30 insulation boards in; the held invoice is matched again.
  inv-02-lindner-boards.pdf          ready         -
ben accepts the toner price and the call-out without a PO, each with a reason.
ben rejects the duplicate and the invoice from an unknown supplier.

DATEV export: 5 invoices, 6 postings -> EXTF_Buchungsstapel_20261201_20261231.csv

"EXTF";700;21;"Buchungsstapel";13;20261210185032845;;"RE";"";"";1001;1;20260101;4;20261201;20261231;...
Umsatz (ohne Soll/Haben-Kz);Soll/Haben-Kennzeichen;WKZ Umsatz;Kurs;Basis-Umsatz;...;Buchungstext
568,58;"H";"EUR";;;;70002;4930;"9";0812;"RE-2026-0412";"070127";;"Kontor Bürobedarf GmbH RE 2026.0412"
42,69;"H";"EUR";;;;70002;4940;"8";0812;"RE-2026-0412";"070127";;"Kontor Bürobedarf GmbH RE 2026.0412"
4496,42;"H";"EUR";;;;70001;3400;"";0812;"RE-2026-1187";"070127";;"Baustoffe Lindner GmbH RE-2026-1187"
...
```

Without an API key the extractor uses the rules baseline, which only knows these sample layouts.
With `ANTHROPIC_API_KEY` or `OPENAI_API_KEY` in `.env` (see `.env.example`) it uses that model and
reads any invoice or receipt. The demo ends with the numbers from `/metrics/extraction`.

## How it is built

| Part         | What                                                   | Stack                                                 |
| ------------ | ------------------------------------------------------ | ----------------------------------------------------- |
| `api/`       | Upload, job queue, match, approvals, DATEV export      | TypeScript, NestJS, PostgreSQL, zod, vitest           |
| `extractor/` | PDF or photo to structured invoice                     | Python 3.13, FastAPI, pydantic, Anthropic and OpenAI SDKs |
| `evals/`     | 13 sample invoices and 5 receipt photos, with ground truth | reportlab and Pillow (to render them), field-level scoring |
| `contracts/` | The JSON Schemas both services and other callers agree on | generated from the pydantic models                 |

A few choices that shape the code (longer notes in [docs/decisions.md](docs/decisions.md)):

- **Money is exact.** Amounts, quantities and rates travel as decimal strings ("1234.56") and are
  computed as bigint micro-units in TypeScript and `Decimal` in Python. VAT is rounded half away
  from zero, once per rate, the way German invoices do it.
- **The match is a pure function.** `threeWayMatch()` gets the invoice and everything it is
  compared with, and returns the exceptions. The rules are unit-tested without a database.
- **The job queue is a Postgres table.** Jobs are written in the same transaction as the change
  that causes them, claimed with `FOR UPDATE SKIP LOCKED`, retried with exponential backoff and
  given up after five attempts. If a worker dies, its lease runs out and the job is handed out
  again. The extractor answers 4xx for a file that will never extract and 503 for "try later",
  so retries are only spent where they can help.
- **Approval checks again, under a lock.** Approving runs the match again with the purchase order
  locked, so two approvers cannot both use the same received quantity (there is a test that
  approves two such invoices at once). A partial unique index makes sure one supplier invoice
  number is booked at most once.
- **One contract, two languages.** The pydantic model generates
  `contracts/extracted-invoice.schema.json`. The API parses every eval truth file with its zod
  schema and recomputes the totals, so the two services cannot drift apart unnoticed.

## Exceptions

| Code                    | Blocks approval | When                                                                 |
| ----------------------- | :-------------: | -------------------------------------------------------------------- |
| `SUPPLIER_UNKNOWN`      |       yes       | No supplier on file with this VAT ID or name                         |
| `DUPLICATE_INVOICE`     |       yes       | An earlier, live invoice has the same supplier and number            |
| `PO_SUPPLIER_MISMATCH`  |       yes       | The purchase order was placed with another supplier                  |
| `CURRENCY_MISMATCH`     |       yes       | Invoice and order are in different currencies                        |
| `ACCOUNT_VAT_MISMATCH`  |       yes       | An automatic account (3400 = 19%) would book a line with another rate |
| `NO_PO_REFERENCE`       |       no        | The invoice names no purchase order                                  |
| `PO_NOT_FOUND`          |       no        | The purchase order it names is not on file                           |
| `LINE_NOT_ON_PO`        |       no        | A line matches no order line, by article number or description       |
| `PRICE_VARIANCE`        |       no        | Unit price more than 2% above the order (lower prices always pass)   |
| `VAT_RATE_MISMATCH`     |       no        | A line's VAT rate differs from the order line                        |
| `QUANTITY_NOT_RECEIVED` |       no        | Billed more than received minus what other invoices already billed   |
| `TOTALS_MISMATCH`       |       no        | Lines, VAT or gross do not add up (2 cents of rounding allowed)      |
| `EXTRACTION_WARNING`    |       no        | IBAN checksum, VAT ID check digit, a future or inconsistent date, fields the model could not read with certainty |

A blocked invoice is fixed at the source (supplier master data, the order) and matched again, or
rejected. A goods receipt automatically matches again every waiting invoice on its order.

## Extraction and evals

```bash
python evals/run.py                                  # rules baseline, free: 282 of 282 fields
python evals/run.py --extractor claude --report      # Claude; needs ANTHROPIC_API_KEY, costs money
python evals/run.py --extractor openai --report      # OpenAI; needs OPENAI_API_KEY, costs money
python evals/run.py --extractor claude --model claude-sonnet-5-5
```

The eval set has 18 cases, listed in `evals/manifest.json`: 12 German and English supplier
invoices, one Italian invoice (Partita IVA, IVA 22% and 10%), and five till receipts rendered as
phone photos, slightly rotated and noisy: German Kassenbons and Italian scontrini, with a weighed
item and up to two VAT rates. Each case is scored on 11 header fields, the line count, and six
fields per line. A run prints accuracy overall, per document kind and per language, the fields
missed most, tokens, cost and p50/p95 latency; `--report` writes the same as a markdown table to
`evals/results/`.

Receipts print gross prices, the contract carries net ones. The model only reports that prices
include VAT; the conversion is done in code, per VAT rate, so the net lines, the VAT summary and
the total add up to the cent (`extractor/app/gross.py`, and the same rule in the eval generator).

The rules baseline was written for the invoice layouts and skips the rest, so its score is a
regression check, not a claim about real-world mail. The model runs are the real measure; CI has
them as a manual job so they never spend money unasked. Prices per model are in
`extractor/app/pricing.py`. To add a case, add it to `evals/cases.py` or `evals/receipts.py` and
run `python evals/generate.py`.

### In production

The same approach (the model reads, code checks, a person approves) runs in Saldo, a private
bookkeeping app I built for a small construction business: workers photograph receipts on site,
the app reads them into expenses, flags items that do not add up or have no category, and a manager
approves them in a queue. `POST /receipts` below is that receipt reading, rebuilt here as a
standalone service. Saldo can already send its photos to this service instead of reading them
itself; that switch is built but not turned on yet.

### Where it could earn money

Because every extraction stores its cost and latency, the cost per document is measured, not
guessed. That makes per-document pricing possible, for example for small businesses or tax
advisors who still type receipts and invoices in by hand. It is not a product yet.

## Receipt batches

The extractor also reads a batch of receipt photos without the invoice pipeline around it.
`POST /receipts` takes 1 to 10 photos (PNG, JPEG or WebP) and, optionally, the caller's own list of
categories. It returns the purchases the photos show: one purchase can span several photos, such as
a long receipt photographed in parts or a receipt with its card slip. Each purchase has the merchant,
date, total paid, VAT lines, items, payment method, document number, a category from the caller's
list, whether the paper looks like an invoice rather than a receipt, and the fields the model could
not read with certainty.

```bash
curl -s localhost:8000/receipts \
  -F files=@receipt-top.jpg -F files=@receipt-bottom.jpg -F files=@card-slip.jpg \
  -F 'categories=[{"id": "materials", "label": "Building materials"}, {"id": "fuel", "label": "Fuel"}]' \
  -F provider=claude
```

`provider` (`claude` or `openai`) and `model` (a model from `pricing.py`) are optional and default
to the configured ones. The answer follows `contracts/receipt-batch.schema.json` and carries the
usage with its estimated cost and a `promptVersion`. The rules baseline cannot read photos, so
without an API key the endpoint answers 503.

As for invoices, the model only records what is printed and code checks the rest. The answer is
validated against the schema, then cleaned: a photo the request did not contain, or one already
used by an earlier purchase, is removed from a purchase; a purchase left without photos is dropped;
a category the caller did not send becomes null; lists are cut to the contract's limits. Each
correction is listed in `warnings`. Amounts are never computed or rounded, so a total that does not
match its items comes back as printed, for the caller to check.

## DATEV export

`POST /exports/datev {"from": "2026-12-01", "to": "2026-12-31"}` writes every approved invoice
dated in the period into one Buchungsstapel and marks it exported in the same transaction.

- 31-field EXTF header (format version 13), column headings, then one posting per expense account
  and VAT rate. Each posting carries fields 1 to 14 of the format.
- Umsatz is the gross amount. Soll/Haben refers to the Konto field, which holds the creditor,
  so an invoice is `H`. Gegenkonto is the expense account, BU-Schlüssel the tax key.
- Belegdatum is `TTMM`; the period must sit inside one fiscal year. Belegfeld 1 is the invoice
  number with the characters DATEV does not allow replaced (`RE 2026.0412` becomes `RE-2026-0412`),
  Belegfeld 2 the due date as `TTMMJJ`.
- Windows-1252, semicolons, decimal comma, CRLF.

This follows DATEV's format description (document 1003221) and the sample on developer.datev.de.
Do a test import with your tax advisor before relying on it.

## API

Every request names a demo user in the `X-User` header: `anna` (clerk), `ben` (approver, limit
10,000 EUR) or `cara` (approver, limit 100,000 EUR). Errors are `application/problem+json` with a
stable `code`.

| Method and path                 | Who      | What                                                       |
| ------------------------------- | -------- | ---------------------------------------------------------- |
| `POST /invoices`                | anyone   | Upload a PDF, PNG, JPEG or WebP (multipart `file`). The same file twice returns the first upload |
| `GET /invoices?status=`         | anyone   | List invoices                                              |
| `GET /invoices/:id`             | anyone   | Extraction, model usage, match, booking proposal and the audit trail |
| `GET /invoices/:id/file`        | anyone   | The original file, with its media type                     |
| `POST /invoices/:id/approve`    | approver | `{"reason": "..."}`, required when there are exceptions    |
| `POST /invoices/:id/reject`     | approver | `{"reason": "..."}`                                        |
| `POST /invoices/:id/rematch`    | anyone   | Match again with today's data, or retry a failed extraction |
| `POST /goods-receipts`          | clerk    | `{"poNumber", "lines": [{"lineNo", "quantity"}]}`          |
| `GET /purchase-orders/:number`  | anyone   | Ordered, received and invoiced quantities per line         |
| `GET /suppliers`                | anyone   | Supplier master data                                       |
| `POST /exports/datev`           | approver | `{"from", "to"}`                                           |
| `GET /exports`                  | anyone   | Past exports                                               |
| `GET /exports/:id/file`         | anyone   | The Buchungsstapel CSV                                     |
| `GET /metrics/extraction`       | anyone   | Extractions, failures, share sent to review, cost and p50/p95 latency, per model |

Any other file type is refused with `415` and the code `UNSUPPORTED_FILE_TYPE`.

## Development

```bash
# API: Node 22+, pnpm, and a Postgres the tests may create databases on
cd api && pnpm install
TEST_DATABASE_URL=postgresql://postgres@localhost:5432/postgres pnpm check

# Extractor and evals: Python 3.12+
pip install -e "extractor[dev]"
pytest extractor && ruff check extractor evals && python evals/run.py --min-accuracy 1.0
```

CI runs both, then starts the whole stack with Docker Compose and runs the demo against it.
Instructions for coding agents are in [AGENTS.md](AGENTS.md).

## Limits

- Authentication is a demo header. A real deployment would put an identity provider in front.
- PDFs are stored in Postgres. Beyond a demo they belong in object storage.
- EUR only, one VAT rate per line, no credit notes, and no reverse charge (§13b UStG) or intra-EU
  acquisitions yet.
- The rules extractor only knows the sample invoice layouts; a model is the extractor for real
  invoices and for every photo.
- `POST /receipts` sends the photos to the model as they were uploaded: it does not remove
  metadata such as a GPS position, and it does not shrink large photos, which a provider may
  refuse. A caller should strip and resize them first (Saldo does both).
- Model prices in `pricing.py` are copied by hand from the providers' price lists; check them
  before trusting a cost figure.
- No model eval results are published here yet: the paid runs are done by hand.
- Every company, VAT ID and IBAN in the samples is invented (with valid check digits).

## Author

Built and maintained by [Mehdi Rezaei](https://github.com/imehdi79).

## License

MIT
