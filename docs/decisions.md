# Decisions

Short records of the choices that shape this repository, with what was given up for each.

## 1. A job queue in Postgres, not Kafka or Redis

**Context.** Upload, extraction and matching are separate steps. Extraction calls a model and can
take seconds or fail for a while; uploads must not wait for it.

**Decision.** A `jobs` table. A job is inserted in the same transaction as the change that causes
it, so there is no window where the invoice exists without its job, or the other way round (no
outbox needed). Workers claim with `FOR UPDATE SKIP LOCKED`, so concurrent workers never take the
same job. A failure is retried with exponential backoff (2, 4, 8 ... seconds, at most five
minutes); after `max_attempts` the job is dead and the handler's `onDead` marks the invoice
failed. A running job carries a lease: if its worker dies, the job is handed out again.

**Trade-off.** Throughput is bounded by one database, which is far beyond what an accounts payable
team produces. A move to a broker would replace `enqueue` and `JobQueue.claim` only; the handlers
are idempotent already, which any at-least-once queue needs.

## 2. Exact decimals end to end

**Decision.** No floats anywhere money is involved. The contract carries decimal strings; the API
computes with bigint micro-units (value x 10^6) and the extractor with `Decimal`. VAT is rounded
half away from zero, once per rate. `api/test/contract.test.ts` recomputes every Python-generated
sample in TypeScript, so both languages have to agree to the cent.

## 3. Approval runs the match again under a lock

**Context.** The match result stored on an invoice can be stale: another invoice on the same order
may have been approved since. Two approvers working at the same time could each approve an invoice
for the same 40 bags of cement that arrived once.

**Decision.** `approve()` locks the invoice and then the purchase order row, runs the match again
with what is approved at that moment, and applies the rules to that fresh result. Approvals on one
order are serialized; approvals on different orders are not. On top, a partial unique index allows
at most one approved or exported invoice per supplier and invoice number.
`api/test/approval-race.test.ts` fires two such approvals at once and expects exactly one to pass.

## 4. Claude with a forced tool, measured against an offline baseline

**Decision.** The extractor sends the PDF as a document and forces a single tool, `record_invoice`,
whose schema mirrors the pydantic model; pydantic validates the answer before it leaves the
service. The prompt asks for what is printed, not corrected values, because the comparison with
the order is the API's job. A rules extractor reads the sample layouts so tests, CI and the demo
need no key, and it doubles as the baseline in `evals/`.

**Trade-off.** The rules baseline will break on any new layout; it is not meant for production.
Evals against Claude cost money and are run by hand (or the manual CI job), not on every push.

## 5. Photos and two providers: the model records, code computes

**Context.** Receipts are photographed, not scanned, and they print prices with VAT included,
while the contract (and DATEV) want net lines. Models are good at reading and unreliable at
arithmetic, and a portfolio of one provider says little about the design.

**Decision.** Claude and OpenAI answer one JSON schema with one prompt (`printed.py`). The schema
adds two fields the contract does not have: `pricesIncludeVat` and `uncertainFields`. Gross to net
happens in `gross.py`: per VAT rate, the VAT is computed from the printed gross sum and the rounding
difference goes to the largest line, so lines, VAT summary and total match the receipt to the cent.
The eval generator implements the same rule independently to build ground truth. Uncertain fields
become an extraction warning, which sends the invoice to review. Each extraction stores tokens,
estimated cost and latency, and the API sums them in `/metrics/extraction`.

**Trade-off.** Prices in `pricing.py` are copied by hand and go stale. The OpenAI path uses strict
structured outputs; PDF input there relies on OpenAI's file input and was not run against the live
API from this repository.

## 6. Receipt batches: categories from the caller, grouping cleaned in code

**Context.** A caller that keeps expenses rather than supplier invoices wants several photos read at
once, grouped into purchases and sorted into its own categories. Categories differ from caller to
caller, and a model asked to group photos can name a photo twice, name one that was not sent, or
make up a category.

**Decision.** `POST /receipts` takes the categories with each request (id, label, optional kind),
so the service holds no category list of its own and works for any caller. The model sees the
labels but only an id goes back, and an id the caller did not send becomes null. The model is told
to pick the category by what was bought, not by the kind of shop. The grouping is cleaned in code
(`to_receipt_batch` in `receipts.py`): each photo belongs to at most one purchase, unknown photo
indexes are dropped, a purchase without photos is dropped, and lists are cut to the contract's
limits. Every correction becomes a warning. The schema the model answers stays strict and static,
because limits such as maxItems are not supported the same way by both providers; the code enforces
them for both.

**Trade-off.** A long category list makes every request longer, so it is capped at 200 entries.
Cleaning cannot fix a wrong grouping, only an impossible one: two receipts the model merged stay
merged, and the caller sees the photos together.
