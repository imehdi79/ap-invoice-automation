# Plan: receipt photos, usage tracking, a second model provider

Branch `feat/ai-invoice-reader`. The pipeline already reads invoice PDFs with Claude, validates the
answer against a schema and routes anything unusual to a reviewer. This round makes it read what a
small business actually collects (photos of till receipts), shows what each extraction costs and how
long it takes, and proves the model provider can be swapped.

## Contract (done first, by the lead)

- `extractor/app/base.py`: `MediaType` (PDF, PNG, JPEG, WebP), `sniff(bytes)` by magic bytes,
  `Extraction` (invoice, input and output tokens, notes) and the `Extractor` protocol
  `extract(data, media_type) -> Extraction`.
- `ExtractionResult` gains `usage: {inputTokens, outputTokens, costUsd, latencyMs}` (always present;
  tokens and cost are null for the rules extractor) and `extractor` may be `openai`.
- Runtime dependency `openai`, dev dependency `pillow` (to render the receipt photos).

## Tasks

Each task has one owner and touches only its own paths.

### A. Extractor (`extractor/app`, `extractor/tests`)

- A1. `claude.py` sends a PNG, JPEG or WebP as an `image` block and a PDF as a `document` block.
- A2. The system prompt covers receipts and invoices in German, Italian and English, with the number
  formats of each; still "as printed, never corrected".
- A3. The tool gains `uncertainFields` (field names the model could not read with certainty). They are
  not part of the invoice; they become one note, so the invoice goes to a reviewer.
- A4. `pricing.py`: a price table per model in USD per million tokens (Decimal), `cost_usd(model,
  input, output)`; unknown model gives null.
- A5. `openai_extractor.py`: the same contract through OpenAI's structured outputs (strict JSON
  schema), images as `image_url` data URLs, PDFs as `file` input; errors mapped to
  ExtractionError / TransientError like Claude's.
- A6. `main.py`: `EXTRACTOR_MODE=openai` (`OPENAI_API_KEY`, `OPENAI_MODEL`), images accepted
  (415 names the four types), cost filled from the price table.
- A7. Tests for all of the above with faked clients; no network.

### B. Evals (`evals/`)

- B1. Five receipt photos (PNG): German and Italian till receipts, rendered with Pillow, slightly
  rotated and noisy, with ground truth. Every company, VAT ID and IBAN invented.
- B2. One Italian supplier invoice PDF (IVA 22% and 10%, Partita IVA with a valid check digit).
- B3. `run.py` reads `.pdf` and `.png` cases, skips cases an extractor cannot read (the rules
  baseline and photos) and reports them as skipped, not failed.
- B4. `run.py` records tokens, cost and latency per case and prints totals, p50 and p95.
- B5. `--extractor openai`, and `--report` writes `evals/results/<extractor>.md`: accuracy per
  field group, per document kind, cost and latency.

### C. API (`api/`)

- C1. Upload accepts PDF, PNG, JPEG and WebP by magic bytes; the type is stored and sent to the
  extractor, and `GET /invoices/:id/file` serves it with that type.
- C2. The zod contract takes `usage` and `openai`.
- C3. A new migration stores extractor, model, tokens, cost and latency per extraction.
- C4. `GET /metrics/extraction`: count, failures, share sent to review, total and average cost,
  p50 and p95 latency, per extractor and model.
- C5. `GET /invoices/:id` shows the usage; the fake extractor and the tests cover it; `pnpm demo`
  prints the cost and latency summary at the end.

### D. Docs and wiring (lead)

- D1. README: receipts, the second provider, usage and metrics, the eval report, where this runs
  in production (Saldo), and where it could earn money.
- D2. `docs/decisions.md`: why uncertain fields go to a person, why cost is estimated from a table.
- D3. `.env.example`, `docker-compose.yml`, `AGENTS.md`, CI (a manual OpenAI eval job).

## Done when

`pnpm check` passes in `api/`, `pytest`, `ruff` and the contract check pass, the rules eval is at
100% on the cases it can read, and the README matches the behaviour. Model evals are run by hand,
because they cost money.

## Changes during the build

- Receipts print gross prices. Instead of adding a field to the contract, the model schema
  (`printed.py`) carries `pricesIncludeVat` and `uncertainFields`, and `gross.py` converts gross to
  net per VAT rate. The invoice contract did not change.
- Eval cases are listed in `evals/manifest.json` (outside `evals/invoices/`, because the API parses
  every JSON file there). The rules baseline skips cases it is not meant to read.
- The upload error code `NOT_A_PDF` became `UNSUPPORTED_FILE_TYPE`.
