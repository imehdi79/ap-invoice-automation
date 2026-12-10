import {
  abs,
  cents,
  dec,
  fmt,
  fmtShort,
  mul,
  percentOf,
  percentage,
  sum,
  type Micro,
} from './decimal.js';
import type { Invoice, InvoiceLine } from './invoice.js';

export interface Supplier {
  id: string;
  name: string;
  /** DATEV creditor account (Kreditorenkonto), e.g. 70001. */
  creditorAccount: string;
  /** G/L account for invoices without a purchase order. */
  defaultExpenseAccount: string;
}

export interface PoLine {
  lineNo: number;
  sku: string | null;
  description: string;
  quantity: Micro;
  unitPrice: Micro;
  vatRate: Micro;
  /** G/L account chosen when the order was placed. */
  expenseAccount: string;
}

export interface PurchaseOrder {
  id: string;
  number: string;
  supplierId: string;
  currency: string;
  lines: PoLine[];
}

export interface Tolerances {
  /** How far above the PO unit price an invoice may go, in percent. Lower prices always pass. */
  pricePercent: Micro;
  /** Rounding slack when totals are recomputed, in currency units. */
  totalsAmount: Micro;
}

export const DEFAULT_TOLERANCES: Tolerances = { pricePercent: dec('2'), totalsAmount: dec('0.02') };

export interface MatchContext {
  supplier: Supplier | null;
  /** Id of another live invoice with the same supplier and invoice number. */
  duplicateOf: string | null;
  /** The purchase order named on the invoice, if it exists. */
  po: PurchaseOrder | null;
  /** PO line number to quantity received on goods receipts. */
  received: ReadonlyMap<number, Micro>;
  /** PO line number to quantity on other approved or exported invoices. */
  invoiced: ReadonlyMap<number, Micro>;
  extractionWarnings: readonly string[];
  tolerances?: Tolerances;
}

export const EXCEPTION_CODES = [
  'SUPPLIER_UNKNOWN',
  'DUPLICATE_INVOICE',
  'PO_SUPPLIER_MISMATCH',
  'CURRENCY_MISMATCH',
  'ACCOUNT_VAT_MISMATCH',
  'NO_PO_REFERENCE',
  'PO_NOT_FOUND',
  'LINE_NOT_ON_PO',
  'PRICE_VARIANCE',
  'VAT_RATE_MISMATCH',
  'QUANTITY_NOT_RECEIVED',
  'TOTALS_MISMATCH',
  'EXTRACTION_WARNING',
] as const;

export type ExceptionCode = (typeof EXCEPTION_CODES)[number];

/**
 * Exceptions nobody can approve past. Fix the master data (or reject the invoice) and re-match.
 * Every other exception can be approved with a written reason.
 */
export const BLOCKING: ReadonlySet<ExceptionCode> = new Set<ExceptionCode>([
  'SUPPLIER_UNKNOWN',
  'DUPLICATE_INVOICE',
  'PO_SUPPLIER_MISMATCH',
  'CURRENCY_MISMATCH',
  'ACCOUNT_VAT_MISMATCH',
]);

export interface MatchException {
  code: ExceptionCode;
  message: string;
  /** 1-based invoice line, when the exception is about one line. */
  line: number | null;
}

export interface LineResult {
  line: number;
  poLineNo: number | null;
  /** Where the line will be booked: the PO line's account, else the supplier default. */
  expenseAccount: string | null;
}

export interface MatchResult {
  status: 'matched' | 'exceptions';
  exceptions: MatchException[];
  lines: LineResult[];
}

/**
 * Three-way match: the invoice against its purchase order (what was ordered, at what price) and
 * the goods receipts (what actually arrived). Pure: every lookup is done by the caller and passed
 * in, so the rules can be tested without a database.
 */
export function threeWayMatch(invoice: Invoice, ctx: MatchContext): MatchResult {
  const tol = ctx.tolerances ?? DEFAULT_TOLERANCES;
  const exceptions: MatchException[] = [];
  const add = (code: ExceptionCode, message: string, line: number | null = null) =>
    exceptions.push({ code, message, line });

  if (!ctx.supplier) {
    const vat = invoice.supplierVatId ? ` (VAT ID ${invoice.supplierVatId})` : '';
    add('SUPPLIER_UNKNOWN', `No supplier on file matches "${invoice.supplierName}"${vat}.`);
  }
  if (ctx.duplicateOf) {
    add(
      'DUPLICATE_INVOICE',
      `Invoice ${invoice.number} from this supplier is already on file (${ctx.duplicateOf}).`,
    );
  }
  for (const warning of ctx.extractionWarnings) add('EXTRACTION_WARNING', warning);
  checkTotals(invoice, tol, add);

  const po = ctx.po;
  if (!invoice.poNumber) {
    add('NO_PO_REFERENCE', 'The invoice does not name a purchase order.');
  } else if (!po) {
    add('PO_NOT_FOUND', `Purchase order ${invoice.poNumber} is not on file.`);
  } else {
    if (ctx.supplier && po.supplierId !== ctx.supplier.id) {
      add('PO_SUPPLIER_MISMATCH', `Purchase order ${po.number} was placed with another supplier.`);
    }
    if (po.currency !== invoice.currency) {
      add(
        'CURRENCY_MISMATCH',
        `The invoice is in ${invoice.currency}, purchase order ${po.number} in ${po.currency}.`,
      );
    }
  }

  const lines: LineResult[] = invoice.lines.map((line, i) => {
    const n = i + 1;
    if (!po)
      return {
        line: n,
        poLineNo: null,
        expenseAccount: ctx.supplier?.defaultExpenseAccount ?? null,
      };
    const poLine = findPoLine(line, po);
    if (!poLine) {
      add(
        'LINE_NOT_ON_PO',
        `Line ${n} ("${line.description}") is not on purchase order ${po.number}.`,
        n,
      );
      return {
        line: n,
        poLineNo: null,
        expenseAccount: ctx.supplier?.defaultExpenseAccount ?? null,
      };
    }
    checkLine(line, n, poLine, tol, add);
    return { line: n, poLineNo: poLine.lineNo, expenseAccount: poLine.expenseAccount };
  });

  if (po) checkReceivedQuantities(invoice, lines, po, ctx, add);

  return { status: exceptions.length ? 'exceptions' : 'matched', exceptions, lines };
}

type Add = (code: ExceptionCode, message: string, line?: number | null) => void;

function checkTotals(invoice: Invoice, tol: Tolerances, add: Add): void {
  invoice.lines.forEach((line, i) => {
    const expected = cents(mul(line.quantity, line.unitPrice));
    if (abs(expected - line.netAmount) > tol.totalsAmount) {
      add(
        'TOTALS_MISMATCH',
        `Line ${i + 1}: ${fmtShort(line.quantity)} x ${fmtShort(line.unitPrice, 2)} is ${fmt(expected)}, the invoice says ${fmt(line.netAmount)}.`,
        i + 1,
      );
    }
  });

  const net = sum(invoice.lines.map((l) => l.netAmount));
  if (abs(net - invoice.netTotal) > tol.totalsAmount) {
    add(
      'TOTALS_MISMATCH',
      `The lines add up to ${fmt(net)} net, the invoice says ${fmt(invoice.netTotal)}.`,
    );
  }

  const vat = sum(netByRate(invoice.lines).map(([rate, amount]) => cents(percentOf(amount, rate))));
  if (abs(vat - invoice.vatTotal) > tol.totalsAmount) {
    add(
      'TOTALS_MISMATCH',
      `VAT on these lines is ${fmt(vat)}, the invoice says ${fmt(invoice.vatTotal)}.`,
    );
  }

  const gross = invoice.netTotal + invoice.vatTotal;
  if (abs(gross - invoice.grossTotal) > tol.totalsAmount) {
    add(
      'TOTALS_MISMATCH',
      `Net ${fmt(invoice.netTotal)} plus VAT ${fmt(invoice.vatTotal)} is ${fmt(gross)}, the invoice says ${fmt(invoice.grossTotal)}.`,
    );
  }
}

function checkLine(line: InvoiceLine, n: number, poLine: PoLine, tol: Tolerances, add: Add): void {
  if (line.vatRate !== poLine.vatRate) {
    add(
      'VAT_RATE_MISMATCH',
      `Line ${n}: VAT ${fmtShort(line.vatRate)}%, the purchase order has ${fmtShort(poLine.vatRate)}%.`,
      n,
    );
  }
  if (line.unitPrice > poLine.unitPrice) {
    const over =
      poLine.unitPrice === 0n
        ? null
        : percentage(line.unitPrice - poLine.unitPrice, poLine.unitPrice);
    if (over === null || over > tol.pricePercent) {
      const by = over === null ? 'is above' : `is ${fmt(over, 1)}% above`;
      add(
        'PRICE_VARIANCE',
        `Line ${n}: unit price ${fmtShort(line.unitPrice, 2)} ${by} the order price ${fmtShort(poLine.unitPrice, 2)} (tolerance ${fmtShort(tol.pricePercent)}%).`,
        n,
      );
    }
  }
}

/** Billed quantity per PO line may not exceed what arrived minus what other invoices billed. */
function checkReceivedQuantities(
  invoice: Invoice,
  lines: readonly LineResult[],
  po: PurchaseOrder,
  ctx: MatchContext,
  add: Add,
): void {
  const billed = new Map<number, { quantity: Micro; firstLine: number }>();
  lines.forEach((result, i) => {
    if (result.poLineNo === null) return;
    const line = invoice.lines[i];
    if (!line) return;
    const entry = billed.get(result.poLineNo);
    if (entry) entry.quantity += line.quantity;
    else billed.set(result.poLineNo, { quantity: line.quantity, firstLine: result.line });
  });

  for (const [lineNo, { quantity, firstLine }] of billed) {
    const received = ctx.received.get(lineNo) ?? 0n;
    const invoiced = ctx.invoiced.get(lineNo) ?? 0n;
    if (quantity > received - invoiced) {
      const poLine = po.lines.find((l) => l.lineNo === lineNo);
      const already = invoiced > 0n ? `, ${fmtShort(invoiced)} already invoiced` : '';
      add(
        'QUANTITY_NOT_RECEIVED',
        `PO line ${lineNo} (${poLine?.description ?? '?'}): ${fmtShort(quantity)} billed, ${fmtShort(received)} received${already}.`,
        firstLine,
      );
    }
  }
}

/** Net amount per VAT rate, in the order the rates first appear. */
export function netByRate(lines: readonly InvoiceLine[]): [Micro, Micro][] {
  const byRate = new Map<Micro, Micro>();
  for (const line of lines)
    byRate.set(line.vatRate, (byRate.get(line.vatRate) ?? 0n) + line.netAmount);
  return [...byRate.entries()];
}

/** Same article number, else the PO line whose description shares the most words (at least half). */
export function findPoLine(line: InvoiceLine, po: PurchaseOrder): PoLine | null {
  const sku = normalizeSku(line.sku);
  if (sku) {
    const bySku = po.lines.find((p) => normalizeSku(p.sku) === sku);
    if (bySku) return bySku;
  }
  let best: PoLine | null = null;
  let bestScore = 0;
  for (const p of po.lines) {
    const score = similarity(line.description, p.description);
    if (score > bestScore) {
      best = p;
      bestScore = score;
    }
  }
  return bestScore >= 0.5 ? best : null;
}

export const normalizeSku = (sku: string | null): string =>
  (sku ?? '').toUpperCase().replace(/[^A-Z0-9]/g, '');

const words = (text: string): Set<string> =>
  new Set(text.toLowerCase().match(/[\p{L}\p{N}]{2,}/gu) ?? []);

/** Jaccard similarity of the word sets: 1 for the same words, 0 for none in common. */
export function similarity(a: string, b: string): number {
  const wa = words(a);
  const wb = words(b);
  if (wa.size === 0 || wb.size === 0) return 0;
  let common = 0;
  for (const w of wa) if (wb.has(w)) common++;
  return common / (wa.size + wb.size - common);
}
