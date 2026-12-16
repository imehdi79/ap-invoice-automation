/**
 * Walk the sample invoices through a running stack: upload, match, review, approve, export, and
 * a summary of what extraction cost.
 *
 *   docker compose up -d --build     (from the repository root)
 *   pnpm demo                        (API_URL defaults to http://localhost:3000)
 *
 * Run it on a fresh database: it uploads the same files every time, and uploads are idempotent.
 */
import { readFileSync, writeFileSync } from 'node:fs';

const API = process.env.API_URL ?? 'http://localhost:3000';
const SAMPLES = new URL('../../evals/invoices/', import.meta.url);

interface Exception {
  code: string;
  message: string;
}
interface Invoice {
  id: string;
  status: string;
  fileName: string;
  match: { exceptions: Exception[] } | null;
}

async function call<T>(user: string, method: string, path: string, body?: unknown): Promise<T> {
  const res = await fetch(`${API}${path}`, {
    method,
    headers: { 'X-User': user, ...(body ? { 'Content-Type': 'application/json' } : {}) },
    body: body ? JSON.stringify(body) : undefined,
  });
  const json = (await res.json()) as T & { detail?: string };
  if (!res.ok) throw new Error(`${method} ${path} -> ${res.status}: ${json.detail ?? ''}`);
  return json;
}

async function upload(name: string): Promise<string> {
  const form = new FormData();
  const pdf = readFileSync(new URL(`${name}.pdf`, SAMPLES));
  form.append('file', new Blob([pdf], { type: 'application/pdf' }), `${name}.pdf`);
  const res = await fetch(`${API}/invoices`, {
    method: 'POST',
    headers: { 'X-User': 'anna' },
    body: form,
  });
  const json = (await res.json()) as { id: string };
  return json.id;
}

/** Poll until every invoice passes `done` (by default: no longer waiting for extraction). */
async function settled(
  ids: string[],
  done: (inv: Invoice) => boolean = (inv) => inv.status !== 'received',
): Promise<Invoice[]> {
  for (let i = 0; i < 120; i++) {
    const all = await Promise.all(ids.map((id) => call<Invoice>('ben', 'GET', `/invoices/${id}`)));
    if (all.every(done)) return all;
    await new Promise((r) => setTimeout(r, 500));
  }
  throw new Error('invoices did not finish processing in 60 s: is the extractor running?');
}

function show(invoices: Invoice[]): void {
  for (const inv of invoices) {
    const codes = inv.match?.exceptions.map((e) => e.code).join(', ') || '-';
    console.log(`  ${inv.fileName.padEnd(34)} ${inv.status.padEnd(13)} ${codes}`);
  }
}

const names = [
  'inv-01-lindner-clean',
  'inv-02-lindner-boards',
  'inv-03-lindner-copy',
  'inv-04-kontor-toner',
  'inv-06-polarbyte-services',
  'inv-07-polarbyte-call-out',
  'inv-08-brandt-unknown',
];

console.log(`Uploading ${names.length} invoices as anna (clerk)...`);
const ids: Record<string, string> = {};
for (const name of names) ids[name] = await upload(name);
const id = (name: string) => ids[name] ?? '';

console.log('\nAfter extraction and the three-way match:');
show(await settled(Object.values(ids)));

console.log('\nben approves the two clean invoices.');
await call('ben', 'POST', `/invoices/${id('inv-01-lindner-clean')}/approve`, {});
await call('ben', 'POST', `/invoices/${id('inv-06-polarbyte-services')}/approve`, {});

console.log('anna books the missing 30 insulation boards in; the held invoice is matched again.');
await call('anna', 'POST', '/goods-receipts', {
  poNumber: 'PO-2026-0102',
  lines: [{ lineNo: 1, quantity: '30' }],
  note: 'Second delivery',
});
show(await settled([id('inv-02-lindner-boards')], (inv) => inv.status === 'ready'));
await call('ben', 'POST', `/invoices/${id('inv-02-lindner-boards')}/approve`, {});

console.log('ben accepts the toner price and the call-out without a PO, each with a reason.');
await call('ben', 'POST', `/invoices/${id('inv-04-kontor-toner')}/approve`, {
  reason: 'Toner price went up on 1 December; confirmed with Kontor by phone.',
});
await call('ben', 'POST', `/invoices/${id('inv-07-polarbyte-call-out')}/approve`, {
  reason: 'Emergency call-out during the network outage on 9 December.',
});

console.log('ben rejects the duplicate and the invoice from an unknown supplier.');
await call('ben', 'POST', `/invoices/${id('inv-03-lindner-copy')}/reject`, {
  reason: 'Second copy of RE-2026-1187, which is already approved.',
});
await call('ben', 'POST', `/invoices/${id('inv-08-brandt-unknown')}/reject`, {
  reason: 'Elektro Brandt is not a supplier of ours; forwarded to purchasing.',
});

const exported = await call<{
  id: string;
  fileName: string;
  invoiceCount: number;
  postingCount: number;
}>('ben', 'POST', '/exports/datev', { from: '2026-12-01', to: '2026-12-31' });
const file = await fetch(`${API}/exports/${exported.id}/file`, { headers: { 'X-User': 'ben' } });
const bytes = Buffer.from(await file.arrayBuffer());
writeFileSync(exported.fileName, bytes);
console.log(
  `\nDATEV export: ${exported.invoiceCount} invoices, ${exported.postingCount} postings -> ${exported.fileName}\n`,
);
console.log(new TextDecoder('windows-1252').decode(bytes));

interface ExtractionMetrics {
  extractions: number;
  failed: number;
  sentToReview: { count: number; share: string | null };
  totalCostUsd: string | null;
  latencyMs: { p50: number | null; p95: number | null };
}
const metrics = await call<ExtractionMetrics>('ben', 'GET', '/metrics/extraction');
const cost =
  metrics.totalCostUsd === null
    ? 'no model cost (rules extractor)'
    : `total cost ${metrics.totalCostUsd} USD`;
console.log(
  `Extraction: ${metrics.extractions} extractions, ${metrics.failed} failed, ` +
    `${metrics.sentToReview.count} sent to review; ${cost}; ` +
    `latency p50 ${metrics.latencyMs.p50 ?? '-'} ms, p95 ${metrics.latencyMs.p95 ?? '-'} ms`,
);
