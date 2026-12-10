import type pg from 'pg';
import { proposeBooking, SKR03, type BookingProposal, type Chart } from '../domain/booking.js';
import { dec, fmtShort, type Micro } from '../domain/decimal.js';
import { toInvoice, type ExtractionResult, type Invoice } from '../domain/invoice.js';
import {
  threeWayMatch,
  type MatchResult,
  type PurchaseOrder,
  type Supplier,
  type Tolerances,
} from '../domain/match.js';

export interface MatchSettings {
  tolerances: Tolerances;
  chart: Chart;
}

export const defaultMatchSettings = (pricePercent = '2'): MatchSettings => ({
  tolerances: { pricePercent: dec(pricePercent), totalsAmount: dec('0.02') },
  chart: SKR03,
});

export interface MatchOutcome {
  status: 'ready' | 'needs_review';
  invoice: Invoice;
  supplierId: string | null;
  poId: string | null;
  match: MatchResult;
  booking: BookingProposal | null;
  /** Quantity this invoice bills per PO line. */
  billed: { lineNo: number; quantity: Micro }[];
}

/**
 * Look up everything the three-way match needs and run it, inside the caller's transaction.
 * The caller holds the invoice row lock; approvals also lock the purchase order first, so two
 * approvals on one order see each other's billed quantities.
 */
export async function runMatch(
  c: pg.PoolClient,
  invoiceId: string,
  settings: MatchSettings,
): Promise<MatchOutcome> {
  const { rows } = await c.query<{ extraction: ExtractionResult; uploaded_at: Date }>(
    'select extraction, uploaded_at from invoices where id = $1',
    [invoiceId],
  );
  const row = rows[0];
  if (!row?.extraction) throw new Error(`invoice ${invoiceId} has not been extracted`);
  const invoice = toInvoice(row.extraction.invoice);

  const supplier = await findSupplier(c, invoice);
  const duplicateOf = supplier
    ? await findEarlierDuplicate(c, invoiceId, supplier.id, invoice.number, row.uploaded_at)
    : null;
  const po = invoice.poNumber ? await loadPurchaseOrder(c, invoice.poNumber) : null;
  const received = po ? await quantities(c, receivedSql, [po.id]) : new Map<number, Micro>();
  const invoiced = po
    ? await quantities(c, invoicedSql, [po.id, invoiceId])
    : new Map<number, Micro>();

  const match = threeWayMatch(invoice, {
    supplier,
    duplicateOf,
    po,
    received,
    invoiced,
    extractionWarnings: row.extraction.warnings,
    tolerances: settings.tolerances,
  });

  let booking: BookingProposal | null = null;
  if (supplier) {
    const proposed = proposeBooking(invoice, supplier, match, settings.chart);
    booking = proposed.proposal;
    match.exceptions.push(...proposed.exceptions);
    if (match.exceptions.length) match.status = 'exceptions';
  }

  const billed = new Map<number, Micro>();
  match.lines.forEach((l, i) => {
    const qty = invoice.lines[i]?.quantity;
    if (l.poLineNo !== null && qty !== undefined)
      billed.set(l.poLineNo, (billed.get(l.poLineNo) ?? 0n) + qty);
  });

  return {
    status: match.status === 'matched' ? 'ready' : 'needs_review',
    invoice,
    supplierId: supplier?.id ?? null,
    poId: po?.id ?? null,
    match,
    booking,
    billed: [...billed.entries()].map(([lineNo, quantity]) => ({ lineNo, quantity })),
  };
}

/** Store a match outcome on the invoice and replace its billed quantities. */
export async function saveMatch(
  c: pg.PoolClient,
  invoiceId: string,
  o: MatchOutcome,
): Promise<void> {
  await c.query(
    `update invoices set status = $2, supplier_id = $3, po_id = $4, invoice_number = $5,
       invoice_date = $6, gross_total = $7, match = $8, booking = $9
     where id = $1`,
    [
      invoiceId,
      o.status,
      o.supplierId,
      o.poId,
      o.invoice.number,
      o.invoice.date,
      fmtShort(o.invoice.grossTotal, 2),
      JSON.stringify(o.match),
      o.booking ? JSON.stringify(o.booking) : null,
    ],
  );
  await c.query('delete from invoice_billed_lines where invoice_id = $1', [invoiceId]);
  for (const b of o.billed) {
    await c.query(
      'insert into invoice_billed_lines (invoice_id, po_id, line_no, quantity) values ($1, $2, $3, $4)',
      [invoiceId, o.poId, b.lineNo, fmtShort(b.quantity)],
    );
  }
}

const normalizeVatId = (v: string) => v.toUpperCase().replace(/[^A-Z0-9]/g, '');

/** By VAT ID first (exact, ignoring spaces), then by name (ignoring case). */
async function findSupplier(c: pg.PoolClient, invoice: Invoice): Promise<Supplier | null> {
  const select = `select id, name, creditor_account, default_expense_account from suppliers`;
  type Row = {
    id: string;
    name: string;
    creditor_account: string;
    default_expense_account: string;
  };
  let row: Row | undefined;
  if (invoice.supplierVatId) {
    row = (
      await c.query<Row>(
        `${select} where regexp_replace(upper(vat_id), '[^A-Z0-9]', '', 'g') = $1`,
        [normalizeVatId(invoice.supplierVatId)],
      )
    ).rows[0];
  }
  row ??= (
    await c.query<Row>(`${select} where lower(name) = lower($1)`, [invoice.supplierName.trim()])
  ).rows[0];
  return row
    ? {
        id: row.id,
        name: row.name,
        creditorAccount: row.creditor_account,
        defaultExpenseAccount: row.default_expense_account,
      }
    : null;
}

/** The earliest other live invoice with the same supplier and number, uploaded before this one. */
async function findEarlierDuplicate(
  c: pg.PoolClient,
  invoiceId: string,
  supplierId: string,
  number: string,
  uploadedAt: Date,
): Promise<string | null> {
  const { rows } = await c.query<{ id: string }>(
    `select id from invoices
     where supplier_id = $1 and invoice_number = $2 and id <> $3
       and status not in ('rejected', 'failed')
       and (uploaded_at, id) < ($4, $3)
     order by uploaded_at, id limit 1`,
    [supplierId, number, invoiceId, uploadedAt],
  );
  return rows[0]?.id ?? null;
}

async function loadPurchaseOrder(c: pg.PoolClient, number: string): Promise<PurchaseOrder | null> {
  const { rows } = await c.query<{
    id: string;
    number: string;
    supplier_id: string;
    currency: string;
  }>(
    'select id, number, supplier_id, currency from purchase_orders where upper(number) = upper($1)',
    [number.trim()],
  );
  const po = rows[0];
  if (!po) return null;
  const lines = await c.query<{
    line_no: number;
    sku: string | null;
    description: string;
    quantity: string;
    unit_price: string;
    vat_rate: string;
    expense_account: string;
  }>(
    `select line_no, sku, description, quantity, unit_price, vat_rate, expense_account
     from purchase_order_lines where po_id = $1 order by line_no`,
    [po.id],
  );
  return {
    id: po.id,
    number: po.number,
    supplierId: po.supplier_id,
    currency: po.currency,
    lines: lines.rows.map((l) => ({
      lineNo: l.line_no,
      sku: l.sku,
      description: l.description,
      quantity: dec(l.quantity),
      unitPrice: dec(l.unit_price),
      vatRate: dec(l.vat_rate),
      expenseAccount: l.expense_account,
    })),
  };
}

const receivedSql = `select line_no, sum(quantity)::text as quantity from goods_receipts
  where po_id = $1 group by line_no`;

const invoicedSql = `select b.line_no, sum(b.quantity)::text as quantity
  from invoice_billed_lines b join invoices i on i.id = b.invoice_id
  where b.po_id = $1 and i.id <> $2 and i.status in ('approved', 'exported')
  group by b.line_no`;

async function quantities(
  c: pg.PoolClient,
  sql: string,
  params: unknown[],
): Promise<Map<number, Micro>> {
  const { rows } = await c.query<{ line_no: number; quantity: string }>(sql, params);
  return new Map(rows.map((r) => [r.line_no, dec(r.quantity)]));
}

export async function recordEvent(
  c: pg.PoolClient | pg.Pool,
  invoiceId: string,
  actor: string,
  type: string,
  data: Record<string, unknown> = {},
): Promise<void> {
  await c.query(
    'insert into invoice_events (invoice_id, actor, type, data) values ($1, $2, $3, $4)',
    [invoiceId, actor, type, JSON.stringify(data)],
  );
}
