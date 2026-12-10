import { pathToFileURL } from 'node:url';
import { Database, migrate } from './database.js';

/**
 * Demo master data: three users, three suppliers, four purchase orders and their goods receipts.
 * The sample invoices in `evals/invoices/` are written against exactly this data.
 * All companies, VAT IDs and IBANs are made up (the check digits are valid).
 */
export const USERS = [
  { id: 'anna', name: 'Anna Keller', role: 'clerk', approvalLimit: null },
  { id: 'ben', name: 'Ben Hoffmann', role: 'approver', approvalLimit: '10000.00' },
  { id: 'cara', name: 'Cara Schulz', role: 'approver', approvalLimit: '100000.00' },
] as const;

const SUPPLIERS = [
  [
    'sup_lindner',
    'Baustoffe Lindner GmbH',
    'DE287654324',
    'DE13720500004471230085',
    '70001',
    '3400',
  ],
  [
    'sup_kontor',
    'Kontor Bürobedarf GmbH',
    'DE814526379',
    'DE84370400445320130000',
    '70002',
    '4930',
  ],
  ['sup_polarbyte', 'Polar Byte IT GmbH', 'DE319402758', 'DE09100100100284620118', '70003', '4806'],
] as const;

type Line = [
  sku: string,
  description: string,
  qty: string,
  price: string,
  vat: string,
  account: string,
];

const ORDERS: {
  id: string;
  number: string;
  supplier: string;
  lines: Line[];
  received: string[];
}[] = [
  {
    id: 'po_0101',
    number: 'PO-2026-0101',
    supplier: 'sup_lindner',
    lines: [
      ['ZE-4250', 'Zement CEM II 25 kg', '40', '6.90', '19', '3400'],
      ['FL-6060', 'Feinsteinzeug 60x60 grau', '120', '24.50', '19', '3400'],
      ['KL-0025', 'Fliesenkleber flexibel 25 kg', '30', '18.75', '19', '3400'],
    ],
    received: ['40', '120', '30'],
  },
  {
    id: 'po_0102',
    number: 'PO-2026-0102',
    supplier: 'sup_lindner',
    lines: [
      ['DA-1200', 'Dämmplatte EPS 035, 120 mm', '80', '11.20', '19', '3400'],
      ['PU-0750', 'PU-Schaum 750 ml', '24', '7.40', '19', '3400'],
    ],
    // Only 50 of the 80 insulation boards have arrived so far.
    received: ['50', '24'],
  },
  {
    id: 'po_0201',
    number: 'PO-2026-0201',
    supplier: 'sup_kontor',
    lines: [
      ['PA-A4-500', 'Kopierpapier A4 80 g, 500 Blatt', '20', '4.99', '19', '4930'],
      ['TO-415-BK', 'Toner TK-415 schwarz', '4', '89.00', '19', '4930'],
      ['BU-BR-26', 'Fachbuch Baurecht 2026', '1', '39.90', '7', '4940'],
    ],
    received: ['20', '4', '1'],
  },
  {
    id: 'po_0301',
    number: 'PO-2026-0301',
    supplier: 'sup_polarbyte',
    lines: [
      ['SV-WART-12', 'Wartung Server und Netzwerk, Dezember 2026', '1', '450.00', '19', '4806'],
      ['LIC-OFF-25', 'Office-Lizenzen, 25 Nutzer, Dezember 2026', '25', '11.70', '19', '4806'],
    ],
    received: ['1', '25'],
  },
];

export async function seed(db: Database): Promise<void> {
  await db.tx(async (c) => {
    for (const u of USERS) {
      await c.query(
        'insert into users (id, name, role, approval_limit) values ($1, $2, $3, $4) on conflict (id) do nothing',
        [u.id, u.name, u.role, u.approvalLimit],
      );
    }
    for (const [id, name, vatId, iban, creditor, account] of SUPPLIERS) {
      await c.query(
        `insert into suppliers (id, name, vat_id, iban, creditor_account, default_expense_account)
         values ($1, $2, $3, $4, $5, $6) on conflict (id) do nothing`,
        [id, name, vatId, iban, creditor, account],
      );
    }
    for (const po of ORDERS) {
      const inserted = await c.query(
        `insert into purchase_orders (id, number, supplier_id, ordered_at) values ($1, $2, $3, '2026-11-24')
         on conflict (id) do nothing`,
        [po.id, po.number, po.supplier],
      );
      if (inserted.rowCount === 0) continue; // already seeded
      for (const [i, [sku, description, qty, price, vat, account]] of po.lines.entries()) {
        await c.query(
          `insert into purchase_order_lines (po_id, line_no, sku, description, quantity, unit_price, vat_rate, expense_account)
           values ($1, $2, $3, $4, $5, $6, $7, $8)`,
          [po.id, i + 1, sku, description, qty, price, vat, account],
        );
        await c.query(
          `insert into goods_receipts (po_id, line_no, quantity, received_by, received_at, note)
           values ($1, $2, $3, 'anna', '2026-12-04T09:30:00Z', 'Delivery note checked')`,
          [po.id, i + 1, po.received[i]],
        );
      }
    }
  });
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const url = process.env.DATABASE_URL;
  if (!url) throw new Error('DATABASE_URL is not set');
  const db = Database.connect(url, 1);
  await migrate(db);
  await seed(db);
  await db.close();
  console.log('Seeded demo users, suppliers, purchase orders and goods receipts.');
}
