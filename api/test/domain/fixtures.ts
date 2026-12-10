import { dec } from '../../src/domain/decimal.js';
import type { Invoice, InvoiceLine } from '../../src/domain/invoice.js';
import type { MatchContext, PurchaseOrder, Supplier } from '../../src/domain/match.js';

export const lindner: Supplier = {
  id: 'sup-lindner',
  name: 'Baustoffe Lindner GmbH',
  creditorAccount: '70001',
  defaultExpenseAccount: '3400',
};

export const po0101: PurchaseOrder = {
  id: 'po-1',
  number: 'PO-2026-0101',
  supplierId: lindner.id,
  currency: 'EUR',
  lines: [
    poLine(1, 'ZE-4250', 'Zement CEM II 25 kg', '40', '6.90'),
    poLine(2, 'FL-6060', 'Feinsteinzeug 60x60 grau', '120', '24.50'),
    poLine(3, 'KL-0025', 'Fliesenkleber flexibel 25 kg', '30', '18.75'),
  ],
};

function poLine(lineNo: number, sku: string, description: string, qty: string, price: string) {
  return {
    lineNo,
    sku,
    description,
    quantity: dec(qty),
    unitPrice: dec(price),
    vatRate: dec('19'),
    expenseAccount: '3400',
  };
}

export function line(
  sku: string | null,
  description: string,
  qty: string,
  price: string,
  net: string,
  vat = '19',
): InvoiceLine {
  return {
    sku,
    description,
    quantity: dec(qty),
    unitPrice: dec(price),
    vatRate: dec(vat),
    netAmount: dec(net),
  };
}

/** The invoice that bills PO-2026-0101 exactly. Net 3,778.50, VAT 717.92, gross 4,496.42. */
export function cleanInvoice(overrides: Partial<Invoice> = {}): Invoice {
  return {
    number: 'RE-2026-1187',
    date: '2026-12-08',
    dueDate: '2027-01-07',
    supplierName: 'Baustoffe Lindner GmbH',
    supplierVatId: 'DE287654324',
    poNumber: 'PO-2026-0101',
    currency: 'EUR',
    lines: [
      line('ZE-4250', 'Zement CEM II 25 kg', '40', '6.90', '276.00'),
      line('FL-6060', 'Feinsteinzeug 60x60 grau', '120', '24.50', '2940.00'),
      line('KL-0025', 'Fliesenkleber flexibel 25 kg', '30', '18.75', '562.50'),
    ],
    netTotal: dec('3778.50'),
    vatTotal: dec('717.92'),
    grossTotal: dec('4496.42'),
    ...overrides,
  };
}

/** Everything received, nothing invoiced yet. */
export function context(overrides: Partial<MatchContext> = {}): MatchContext {
  return {
    supplier: lindner,
    duplicateOf: null,
    po: po0101,
    received: new Map([
      [1, dec('40')],
      [2, dec('120')],
      [3, dec('30')],
    ]),
    invoiced: new Map(),
    extractionWarnings: [],
    ...overrides,
  };
}

export const kontor: Supplier = {
  id: 'sup-kontor',
  name: 'Kontor Bürobedarf GmbH',
  creditorAccount: '70002',
  defaultExpenseAccount: '4930',
};

/** Paper and toner at 19% (office supplies, 4930) and a book at 7% (4940). */
export const officeInvoice: Invoice = {
  number: 'RE 2026.0412',
  date: '2026-12-08',
  dueDate: '2027-01-07',
  supplierName: kontor.name,
  supplierVatId: 'DE814526379',
  poNumber: 'PO-2026-0201',
  currency: 'EUR',
  lines: [
    line('PA-A4-500', 'Kopierpapier A4 80 g, 500 Blatt', '20', '4.99', '99.80'),
    line('TO-415-BK', 'Toner TK-415 schwarz', '4', '89.00', '356.00'),
    line('BU-BR-26', 'Fachbuch Baurecht 2026', '1', '39.90', '39.90', '7'),
  ],
  netTotal: dec('495.70'),
  vatTotal: dec('89.39'),
  grossTotal: dec('585.09'),
};
