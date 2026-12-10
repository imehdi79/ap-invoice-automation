# AP invoice automation

Supplier invoices in, DATEV bookings out.

An accounts payable pipeline: it reads supplier invoice PDFs with Claude and checks each one
against its purchase order and the goods actually received (a three-way match). Anything unusual
goes to a person to approve, and approved invoices are exported as a DATEV Buchungsstapel that a
German tax advisor can import.

[![CI](https://github.com/imehdi79/ap-invoice-automation/actions/workflows/ci.yml/badge.svg)](https://github.com/imehdi79/ap-invoice-automation/actions/workflows/ci.yml)

```mermaid
flowchart LR
  U[PDF upload] -->|job: extract| X[Extractor<br/>Claude or offline rules]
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

- **Reads the invoice.** Claude gets the PDF itself (scans too) and has to answer through a tool
  with a fixed schema: invoice number, dates, supplier, VAT ID, IBAN, purchase order, lines and
  totals. An offline rules extractor reads the sample layouts, so everything runs without an API key.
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

Without `ANTHROPIC_API_KEY` the extractor uses the rules baseline, which only knows these sample
layouts. With a key in `.env` (see `.env.example`) it uses Claude and reads any invoice.

## How it is built

| Part         | What                                                   | Stack                                                 |
| ------------ | ------------------------------------------------------ | ----------------------------------------------------- |
| `api/`       | Upload, job queue, match, approvals, DATEV export      | TypeScript, NestJS, PostgreSQL, zod, vitest           |
| `extractor/` | PDF to structured invoice                              | Python 3.13, FastAPI, pydantic, pypdf, Anthropic SDK  |
| `evals/`     | 12 sample invoices in 3 layouts, with ground truth     | reportlab (to render them), field-level scoring       |
| `contracts/` | The JSON Schema both services agree on                 | generated from the pydantic model                     |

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
| `EXTRACTION_WARNING`    |       no        | IBAN checksum, VAT ID check digit, a future or inconsistent date     |

A blocked invoice is fixed at the source (supplier master data, the order) and matched again, or
rejected. A goods receipt automatically matches again every waiting invoice on its order.

## Extraction and evals

```bash
python evals/run.py                                 # rules baseline, free: 282 of 282 fields
python evals/run.py --extractor claude              # Claude; needs ANTHROPIC_API_KEY, costs money
python evals/run.py --extractor claude --model claude-sonnet-5-5
```

Each invoice is scored on 11 header fields, the line count, and six fields per line. The rules
baseline was written for these layouts, so its score is a regression check, not a claim about
real-world mail. The Claude run is the real measure; CI has it as a manual job so it never spends
money unasked. To add a case, add it to `evals/cases.py` and run `python evals/generate.py`.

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
| `POST /invoices`                | anyone   | Upload a PDF (multipart `file`). The same file twice returns the first upload |
| `GET /invoices?status=`         | anyone   | List invoices                                              |
| `GET /invoices/:id`             | anyone   | Extraction, match, booking proposal and the audit trail    |
| `GET /invoices/:id/file`        | anyone   | The original PDF                                           |
| `POST /invoices/:id/approve`    | approver | `{"reason": "..."}`, required when there are exceptions    |
| `POST /invoices/:id/reject`     | approver | `{"reason": "..."}`                                        |
| `POST /invoices/:id/rematch`    | anyone   | Match again with today's data, or retry a failed extraction |
| `POST /goods-receipts`          | clerk    | `{"poNumber", "lines": [{"lineNo", "quantity"}]}`          |
| `GET /purchase-orders/:number`  | anyone   | Ordered, received and invoiced quantities per line         |
| `GET /suppliers`                | anyone   | Supplier master data                                       |
| `POST /exports/datev`           | approver | `{"from", "to"}`                                           |
| `GET /exports`                  | anyone   | Past exports                                               |
| `GET /exports/:id/file`         | anyone   | The Buchungsstapel CSV                                     |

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
- EUR only, one VAT rate per line, invoices only (no credit notes), and no reverse charge (§13b
  UStG) or intra-EU acquisitions yet.
- The rules extractor only knows the sample layouts; Claude is the extractor for real invoices.
- Every company, VAT ID and IBAN in the samples is invented (with valid check digits).

## License

MIT
