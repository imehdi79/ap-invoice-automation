/**
 * Schema migrations, applied in order by `migrate()`. SQL lives here rather than in .sql files so
 * the build output carries it without a copy step. Never edit an applied migration: add a new one.
 */
export const MIGRATIONS: readonly { version: string; sql: string }[] = [
  {
    version: '001_init',
    sql: /* sql */ `
create table users (
  id text primary key,
  name text not null,
  role text not null check (role in ('clerk', 'approver')),
  -- Highest gross amount this approver may approve. Null for clerks.
  approval_limit numeric(14, 2)
);

create table suppliers (
  id text primary key,
  name text not null,
  vat_id text unique,
  iban text,
  creditor_account text not null unique,
  default_expense_account text not null
);

create table purchase_orders (
  id text primary key,
  number text not null unique,
  supplier_id text not null references suppliers (id),
  currency char(3) not null default 'EUR',
  ordered_at date not null default current_date
);

create table purchase_order_lines (
  po_id text not null references purchase_orders (id),
  line_no int not null,
  sku text,
  description text not null,
  quantity numeric(18, 6) not null check (quantity > 0),
  unit_price numeric(18, 6) not null check (unit_price >= 0),
  vat_rate numeric(5, 2) not null check (vat_rate >= 0),
  expense_account text not null,
  primary key (po_id, line_no)
);

-- Append-only: a receipt is never edited. A correction is a new row with its own note.
create table goods_receipts (
  id bigserial primary key,
  po_id text not null,
  line_no int not null,
  quantity numeric(18, 6) not null check (quantity > 0),
  received_at timestamptz not null default now(),
  received_by text not null references users (id),
  note text,
  foreign key (po_id, line_no) references purchase_order_lines (po_id, line_no)
);
create index goods_receipts_po on goods_receipts (po_id, line_no);

create table datev_exports (
  id bigserial primary key,
  period_from date not null,
  period_to date not null,
  file_name text not null,
  content bytea not null,
  invoice_count int not null,
  posting_count int not null,
  created_by text not null references users (id),
  created_at timestamptz not null default now()
);

create table invoices (
  id text primary key,
  status text not null check (
    status in ('received', 'ready', 'needs_review', 'approved', 'rejected', 'exported', 'failed')
  ),
  file_name text not null,
  file_sha256 text not null unique,
  file bytea not null,
  uploaded_by text not null references users (id),
  uploaded_at timestamptz not null default now(),
  extraction jsonb,
  supplier_id text references suppliers (id),
  invoice_number text,
  invoice_date date,
  po_id text references purchase_orders (id),
  gross_total numeric(14, 2),
  match jsonb,
  booking jsonb,
  decided_by text references users (id),
  decided_at timestamptz,
  decision_reason text,
  export_id bigint references datev_exports (id)
);
create index invoices_status on invoices (status, uploaded_at);
-- One supplier invoice number can be paid once: at most one approved or exported invoice per
-- supplier and number, enforced by the database even when two approvals race.
create unique index invoices_booked_once on invoices (supplier_id, invoice_number)
  where status in ('approved', 'exported');

-- Quantities this invoice bills per PO line, written by the match. Approved and exported rows are
-- what other invoices on the same PO count as "already invoiced".
create table invoice_billed_lines (
  invoice_id text not null references invoices (id) on delete cascade,
  po_id text not null,
  line_no int not null,
  quantity numeric(18, 6) not null,
  primary key (invoice_id, po_id, line_no),
  foreign key (po_id, line_no) references purchase_order_lines (po_id, line_no)
);
create index invoice_billed_lines_po on invoice_billed_lines (po_id, line_no);

-- Audit trail: append-only, one row per thing that happened to an invoice.
create table invoice_events (
  id bigserial primary key,
  invoice_id text not null references invoices (id),
  at timestamptz not null default now(),
  actor text not null,
  type text not null,
  data jsonb not null default '{}'
);
create index invoice_events_invoice on invoice_events (invoice_id, id);

-- Job queue. Workers claim with FOR UPDATE SKIP LOCKED; a job whose lease expired (the worker
-- died) is claimed again. Jobs are enqueued in the same transaction as the change that causes them.
create table jobs (
  id bigserial primary key,
  kind text not null,
  payload jsonb not null,
  status text not null default 'queued' check (status in ('queued', 'running', 'done', 'dead')),
  attempts int not null default 0,
  max_attempts int not null default 5,
  run_after timestamptz not null default now(),
  locked_at timestamptz,
  last_error text,
  created_at timestamptz not null default now(),
  finished_at timestamptz
);
create index jobs_due on jobs (run_after, id) where status = 'queued';
create index jobs_running on jobs (locked_at) where status = 'running';
`,
  },
  {
    version: '002_invoice_media_type',
    sql: /* sql */ `
-- Invoices may arrive as PDF or as a photo. The type is sniffed from the file's first bytes on
-- upload; everything stored before this migration was a PDF.
alter table invoices add column media_type text not null default 'application/pdf'
  check (media_type in ('application/pdf', 'image/png', 'image/jpeg', 'image/webp'));
`,
  },
  {
    version: '003_extractions',
    sql: /* sql */ `
-- What each successful extraction cost: one row per invoice, written in the same transaction as
-- the extraction result. A failed attempt writes nothing; a job that runs twice cannot add a second
-- row (primary key), so the metrics never count an extraction twice.
create table extractions (
  invoice_id text primary key references invoices (id),
  extractor text not null check (extractor in ('rules', 'claude', 'openai')),
  model text,
  input_tokens int check (input_tokens >= 0),
  output_tokens int check (output_tokens >= 0),
  -- Estimated in USD from the extractor's price table. Null when no model was called or the
  -- model is not in the table.
  cost_usd numeric(18, 6),
  latency_ms int not null check (latency_ms >= 0),
  extracted_at timestamptz not null default now()
);
create index extractions_model on extractions (extractor, model);
`,
  },
];
