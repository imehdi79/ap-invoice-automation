# AGENTS.md

Instructions for AI coding agents working on this repository. Claude Code reads them through
`CLAUDE.md`; other agents read this file directly. Humans: start with `README.md`.

## What this is

An accounts payable pipeline in two services. `api/` (TypeScript, NestJS, Postgres) takes invoice
uploads, runs the extract and match jobs on a Postgres job queue, handles approvals and writes DATEV
exports. `extractor/` (Python, FastAPI) turns a PDF into the contract in
`contracts/extracted-invoice.schema.json`, from a PDF or a photo, with Claude, OpenAI or an
offline rules baseline. `evals/` holds
sample invoices with ground truth and scores extractors against them.

## Commands

| Where        | Command                                         | What it does                                               |
| ------------ | ----------------------------------------------- | ---------------------------------------------------------- |
| `api/`       | `pnpm install`                                  | Install (pnpm 10, Node 22+)                                |
| `api/`       | `pnpm check`                                    | Typecheck, lint, format check, tests, build. **Run before you finish.** Needs `TEST_DATABASE_URL` |
| `api/`       | `pnpm test`                                     | Unit tests, plus integration tests on a real Postgres      |
| `api/`       | `pnpm dev` / `pnpm demo`                        | Run the API / walk the samples through a running stack     |
| root         | `pip install -e "extractor[dev]"`               | Install the extractor with test tools                      |
| root         | `pytest extractor`                              | Extractor tests (Claude is faked)                          |
| root         | `ruff check extractor evals && ruff format --check extractor evals` | Lint and format check            |
| root         | `python evals/run.py`                           | Score the rules baseline; must stay at 100%                |
| root         | `python evals/run.py --extractor claude`        | Score Claude. **Costs money: only when asked**             |
| root         | `python evals/run.py --extractor openai`        | Score OpenAI. **Costs money: only when asked**             |
| root         | `python extractor/scripts/export_schema.py`     | Regenerate the contract schemas after changing a model     |
| root         | `docker compose up -d --build --wait`           | The whole stack with demo data                             |

## Map

- `api/src/domain/`: pure logic, no I/O. `decimal.ts` (exact arithmetic), `invoice.ts` (the zod
  contract), `match.ts` (three-way match and exception codes), `booking.ts` (accounts and tax keys),
  `datev.ts` (the EXTF writer and Windows-1252 encoding).
- `api/src/invoices/`: `matcher.ts` loads what the match needs inside a transaction, `pipeline.ts`
  holds the extract and match job handlers, `invoices.service.ts` upload, approve, reject, re-match.
- `api/src/queue/`: `job-queue.ts` (enqueue, claim, retry, dead), `worker.ts` (polling loops).
- `api/src/db/`: `migrations.ts` (SQL, append-only), `database.ts`, `seed.ts` (demo master data).
- `extractor/app/`: `schema.py` (contract), `base.py` (media types, the `Extractor` protocol),
  `printed.py` (the schema and prompt both models answer), `gross.py` (receipt prices to net),
  `rules.py`, `claude.py`, `openai_extractor.py`, `pricing.py`, `checks.py`, `main.py`.
- `extractor/app/receipts.py`: `POST /receipts` (photo batches): the schema and prompt both models
  answer, the caller's categories, the cleaning of the answer, and the contract
  `contracts/receipt-batch.schema.json` is generated from.
- `evals/`: `manifest.json` (every case), `cases.py` and `receipts.py` (the samples), `generate.py`
  (files and truth), `run.py` (scoring, cost and latency).
- `api/src/metrics/`: `GET /metrics/extraction`.
- `docs/decisions.md`: why the queue, the decimals and the approval lock look the way they do.

## Rules

- **No floats for money, quantities or rates.** Use `dec()` and the helpers in `decimal.ts`, or
  `Decimal` in Python. Round with the helpers, never with `toFixed` or `round()`.
- **Domain code stays pure.** Nothing in `api/src/domain/` imports Nest, `pg` or other folders;
  ESLint enforces it. New rules go into the domain with unit tests first.
- **Every exception code** has a unit test, a clear message for the reviewer (what is wrong, with
  the numbers), an entry in `EXCEPTION_CODES`, and a row in the README table. Decide on purpose
  whether it belongs in `BLOCKING`.
- **Job handlers are idempotent.** Check the invoice status before acting; a job can run twice.
  Enqueue jobs on the transaction's client, never after commit.
- **Changing the contract** means: the pydantic model, `export_schema.py`, the zod schema in
  `invoice.ts`, the model schema in `printed.py` (a test compares them), and the truth files.
  The receipt batch contract is used by callers outside this repository: keep its field names and
  meaning, change `SCHEMA` and the models in `receipts.py` together, regenerate the schema file, and
  bump `PROMPT_VERSION` when the prompt changes.
- **Models record, code computes.** The prompt asks for what is printed; arithmetic such as gross
  to net lives in Python with unit tests. Keep the Claude and OpenAI paths on the same schema.
- **Tests never call a model or the network.** The API tests fake the extractor; the extractor
  tests fake the Anthropic and OpenAI clients.
- **Migrations are append-only.** Add a new entry to `MIGRATIONS`; never edit an applied one.
- **Sample data is invented.** Keep VAT IDs and IBANs valid but fictional; never use real ones.
- **Secrets:** never commit `.env` files or print `ANTHROPIC_API_KEY` or `OPENAI_API_KEY`.

## Definition of done

`pnpm check` passes in `api/`, the Python checks pass, the rules eval is at 100%, and the README
says so if behaviour, an endpoint or an exception code changed.
