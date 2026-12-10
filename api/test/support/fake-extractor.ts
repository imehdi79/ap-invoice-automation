import type { ExtractedInvoice, ExtractionResult } from '../../src/domain/invoice.js';
import { Extractor } from '../../src/extractor/extractor.js';
import { PermanentError } from '../../src/queue/job-queue.js';

/** A tiny "PDF" that names its case: the fake extractor answers from `cases` by that name. */
export const pdf = (name: string, salt = '') =>
  Buffer.from(`%PDF-1.7\n% case:${name}${salt}\n%%EOF\n`);

type Line = [
  sku: string | null,
  description: string,
  qty: string,
  price: string,
  net: string,
  vat?: string,
];

export function invoice(
  partial: Omit<Partial<ExtractedInvoice>, 'lines'> & {
    lines: Line[];
    netTotal: string;
    vatTotal: string;
    grossTotal: string;
  },
): ExtractedInvoice {
  return {
    invoiceNumber: 'RE-2026-1187',
    invoiceDate: '2026-12-08',
    dueDate: '2027-01-07',
    supplierName: 'Baustoffe Lindner GmbH',
    supplierVatId: 'DE287654324',
    supplierIban: 'DE13720500004471230085',
    poNumber: 'PO-2026-0101',
    currency: 'EUR',
    ...partial,
    lines: partial.lines.map(
      ([sku, description, quantity, unitPrice, netAmount, vatRate = '19']) => ({
        sku,
        description,
        quantity,
        unitPrice,
        vatRate,
        netAmount,
      }),
    ),
  };
}

const cement = (qty: string, net: string): Line => [
  'ZE-4250',
  'Zement CEM II 25 kg',
  qty,
  '6.90',
  net,
];

/** The cases the API tests upload. Amounts are worked out by hand and checked by the match. */
export const cases: Record<string, ExtractedInvoice | 'unreadable'> = {
  'lindner-clean': invoice({
    lines: [
      cement('40', '276.00'),
      ['FL-6060', 'Feinsteinzeug 60x60 grau', '120', '24.50', '2940.00'],
      ['KL-0025', 'Fliesenkleber flexibel 25 kg', '30', '18.75', '562.50'],
    ],
    netTotal: '3778.50',
    vatTotal: '717.92',
    grossTotal: '4496.42',
  }),
  // Same supplier and number as lindner-clean: a second copy of the same bill.
  'lindner-duplicate': invoice({
    invoiceDate: '2026-12-09',
    lines: [cement('40', '276.00')],
    netTotal: '276.00',
    vatTotal: '52.44',
    grossTotal: '328.44',
  }),
  'lindner-boards': invoice({
    invoiceNumber: 'RE-2026-1203',
    invoiceDate: '2026-12-09',
    poNumber: 'PO-2026-0102',
    lines: [
      ['DA-1200', 'Dämmplatte EPS 035, 120 mm', '80', '11.20', '896.00'],
      ['PU-0750', 'PU-Schaum 750 ml', '24', '7.40', '177.60'],
    ],
    netTotal: '1073.60',
    vatTotal: '203.98',
    grossTotal: '1277.58',
  }),
  'cement-a': invoice({
    invoiceNumber: 'RE-2026-1301',
    lines: [cement('40', '276.00')],
    netTotal: '276.00',
    vatTotal: '52.44',
    grossTotal: '328.44',
  }),
  'cement-b': invoice({
    invoiceNumber: 'RE-2026-1302',
    lines: [cement('40', '276.00')],
    netTotal: '276.00',
    vatTotal: '52.44',
    grossTotal: '328.44',
  }),
  'kontor-toner-price': invoice({
    invoiceNumber: 'RE 2026.0412',
    supplierName: 'Kontor Bürobedarf GmbH',
    supplierVatId: 'DE 814 526 379',
    supplierIban: 'DE84370400445320130000',
    poNumber: 'PO-2026-0201',
    lines: [
      ['PA-A4-500', 'Kopierpapier A4 80 g, 500 Blatt', '20', '4.99', '99.80'],
      ['TO-415-BK', 'Toner TK-415 schwarz', '4', '94.50', '378.00'],
      ['BU-BR-26', 'Fachbuch Baurecht 2026', '1', '39.90', '39.90', '7'],
    ],
    netTotal: '517.70',
    vatTotal: '93.57',
    grossTotal: '611.27',
  }),
  'polarbyte-no-po-large': invoice({
    invoiceNumber: 'INV-PB-2026-130',
    supplierName: 'Polar Byte IT GmbH',
    supplierVatId: 'DE319402758',
    supplierIban: 'DE09100100100284620118',
    poNumber: null,
    lines: [[null, 'Server hardware replacement, installed', '1', '10500.00', '10500.00']],
    netTotal: '10500.00',
    vatTotal: '1995.00',
    grossTotal: '12495.00',
  }),
  'polarbyte-large-b': invoice({
    invoiceNumber: 'INV-PB-2026-131',
    supplierName: 'Polar Byte IT GmbH',
    supplierVatId: 'DE319402758',
    supplierIban: 'DE09100100100284620118',
    poNumber: null,
    lines: [[null, 'Storage array, installed', '1', '10500.00', '10500.00']],
    netTotal: '10500.00',
    vatTotal: '1995.00',
    grossTotal: '12495.00',
  }),
  'unknown-supplier': invoice({
    invoiceNumber: 'EB-55120',
    supplierName: 'Elektro Brandt GmbH',
    supplierVatId: 'DE265193841',
    supplierIban: 'DE14760501011129384750',
    poNumber: null,
    lines: [[null, 'Prüfung ortsveränderlicher Geräte', '1', '180.00', '180.00']],
    netTotal: '180.00',
    vatTotal: '34.20',
    grossTotal: '214.20',
  }),
  scan: 'unreadable',
};

export class FakeExtractor extends Extractor {
  calls = 0;

  extract(_fileName: string, file: Buffer): Promise<ExtractionResult> {
    this.calls++;
    const name = /case:([a-z0-9-]+)/.exec(file.toString('latin1'))?.[1] ?? '';
    const found = cases[name];
    if (found === undefined) return Promise.reject(new Error(`no fake case "${name}"`));
    if (found === 'unreadable') {
      return Promise.reject(
        new PermanentError('The extractor could not read this file (422): no text layer'),
      );
    }
    return Promise.resolve({ invoice: found, extractor: 'rules', model: null, warnings: [] });
  }
}
