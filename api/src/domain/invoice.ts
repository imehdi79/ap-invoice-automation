import { z } from 'zod';
import { dec, type Micro } from './decimal.js';

/**
 * What the extractor returns: the contract between the Python service and this API.
 * `contracts/extracted-invoice.schema.json` is generated from the same model on the Python side;
 * the API tests parse every eval truth file with this schema, so a drift fails CI.
 */
const decimal = z.string().regex(/^-?\d+(\.\d+)?$/, 'expected a decimal string such as "1234.56"');

export const ExtractedLineSchema = z.object({
  sku: z.string().min(1).nullable(),
  description: z.string().min(1),
  quantity: decimal,
  unitPrice: decimal,
  vatRate: decimal,
  netAmount: decimal,
});

export const ExtractedInvoiceSchema = z.object({
  invoiceNumber: z.string().min(1),
  invoiceDate: z.iso.date(),
  dueDate: z.iso.date().nullable(),
  supplierName: z.string().min(1),
  supplierVatId: z.string().min(1).nullable(),
  supplierIban: z.string().min(1).nullable(),
  poNumber: z.string().min(1).nullable(),
  currency: z.string().regex(/^[A-Z]{3}$/),
  lines: z.array(ExtractedLineSchema).min(1),
  netTotal: decimal,
  vatTotal: decimal,
  grossTotal: decimal,
});

export const ExtractionResultSchema = z.object({
  invoice: ExtractedInvoiceSchema,
  extractor: z.enum(['rules', 'claude']),
  model: z.string().nullable(),
  warnings: z.array(z.string()),
});

export type ExtractedInvoice = z.infer<typeof ExtractedInvoiceSchema>;
export type ExtractionResult = z.infer<typeof ExtractionResultSchema>;

export interface InvoiceLine {
  sku: string | null;
  description: string;
  quantity: Micro;
  unitPrice: Micro;
  /** Percent: 19 is dec("19"). */
  vatRate: Micro;
  netAmount: Micro;
}

/** An extracted invoice with exact numbers, ready for matching and booking. */
export interface Invoice {
  number: string;
  date: string;
  dueDate: string | null;
  supplierName: string;
  supplierVatId: string | null;
  poNumber: string | null;
  currency: string;
  lines: InvoiceLine[];
  netTotal: Micro;
  vatTotal: Micro;
  grossTotal: Micro;
}

export function toInvoice(x: ExtractedInvoice): Invoice {
  return {
    number: x.invoiceNumber,
    date: x.invoiceDate,
    dueDate: x.dueDate,
    supplierName: x.supplierName,
    supplierVatId: x.supplierVatId,
    poNumber: x.poNumber,
    currency: x.currency,
    lines: x.lines.map((l) => ({
      sku: l.sku,
      description: l.description,
      quantity: dec(l.quantity),
      unitPrice: dec(l.unitPrice),
      vatRate: dec(l.vatRate),
      netAmount: dec(l.netAmount),
    })),
    netTotal: dec(x.netTotal),
    vatTotal: dec(x.vatTotal),
    grossTotal: dec(x.grossTotal),
  };
}
