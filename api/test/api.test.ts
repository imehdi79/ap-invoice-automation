import type request from 'supertest';
import { afterAll, beforeAll, describe, expect, it } from 'vitest';
import { enqueue } from '../src/queue/job-queue.js';
import { pdf, png } from './support/fake-extractor.js';
import { startApp, type TestApp } from './support/app.js';

let t: TestApp;
beforeAll(async () => {
  t = await startApp();
});
afterAll(async () => {
  await t.close();
});

type Exception = { code: string; message: string };

/** supertest parser that keeps a binary body as a Buffer. */
const binary = (r: request.Response, cb: (err: Error | null, body: Buffer) => void): void => {
  const chunks: Buffer[] = [];
  r.on('data', (c: Buffer) => chunks.push(c));
  r.on('end', () => cb(null, Buffer.concat(chunks)));
};

async function upload(name: string, user = 'anna', salt = '') {
  const res = await t.http
    .post('/invoices')
    .set('X-User', user)
    .attach('file', pdf(name, salt), `${name}.pdf`);
  expect([200, 201]).toContain(res.status);
  return res.body as { id: string; status: string; duplicateFile: boolean };
}

async function get(id: string) {
  const res = await t.http.get(`/invoices/${id}`).set('X-User', 'ben');
  expect(res.status).toBe(200);
  return res.body as {
    status: string;
    match: { exceptions: Exception[] } | null;
    booking: { lines: { expenseAccount: string; taxKey: string | null; gross: string }[] } | null;
    events: { type: string; actor: string; data: Record<string, unknown> }[];
  };
}

const approve = (id: string, user: string, reason?: string) =>
  t.http
    .post(`/invoices/${id}/approve`)
    .set('X-User', user)
    .send(reason ? { reason } : {});

const codes = (inv: { match: { exceptions: Exception[] } | null }) =>
  inv.match?.exceptions.map((e) => e.code) ?? [];

describe('authentication and upload', () => {
  it('needs a known user', async () => {
    expect((await t.http.get('/invoices')).body).toMatchObject({ status: 401, code: 'NO_USER' });
    const res = await t.http.get('/invoices').set('X-User', 'mallory');
    expect(res.status).toBe(401);
    expect(res.headers['content-type']).toContain('application/problem+json');
  });

  it('answers /health without a user', async () => {
    const res = await t.http.get('/health');
    expect(res.status).toBe(200);
    expect(res.body.status).toBe('ok');
  });

  it('refuses a file that is not a PDF, PNG, JPEG or WebP, by its bytes', async () => {
    const res = await t.http
      .post('/invoices')
      .set('X-User', 'anna')
      .attach('file', Buffer.from('hello'), 'note.txt');
    expect(res.status).toBe(415);
    expect(res.headers['content-type']).toContain('application/problem+json');
    expect(res.body.code).toBe('UNSUPPORTED_FILE_TYPE');
    expect(res.body.detail).toBe(
      'note.txt is not a PDF, PNG, JPEG or WebP file. Upload the invoice as one of those four types.',
    );

    const renamed = await t.http
      .post('/invoices')
      .set('X-User', 'anna')
      .attach('file', Buffer.from('plain text'), 'invoice.pdf');
    expect(renamed.status).toBe(415);
    expect(await t.drain()).toBe(0);
  });

  it('accepts a photographed receipt, tells the extractor it is a PNG and serves it as one', async () => {
    const before = t.extractor.mediaTypes.length;
    const res = await t.http
      .post('/invoices')
      .set('X-User', 'anna')
      .attach('file', png('unknown-supplier', ' photo'), 'receipt.png');
    expect(res.status).toBe(201);
    expect(res.body).toMatchObject({ mediaType: 'image/png', duplicateFile: false });
    await t.drain();
    expect(t.extractor.mediaTypes.slice(before)).toEqual(['image/png']);

    const inv = await t.http.get(`/invoices/${res.body.id}`).set('X-User', 'ben');
    expect(inv.body).toMatchObject({ mediaType: 'image/png', status: 'needs_review' });

    const file = await t.http
      .get(`/invoices/${res.body.id}/file`)
      .set('X-User', 'ben')
      .buffer(true)
      .parse(binary);
    expect(file.status).toBe(200);
    expect(file.headers['content-type']).toBe('image/png');
    expect((file.body as Buffer).subarray(0, 4).toString('latin1')).toBe('\x89PNG');

    // Reject it so it does not count in the DATEV export or the approval tests below.
    await t.http
      .post(`/invoices/${res.body.id}/reject`)
      .set('X-User', 'ben')
      .send({ reason: 'Test receipt from an unknown shop.' });
  });
});

describe('the pipeline', () => {
  let cleanId: string;

  it('extracts and matches an invoice that fits its order: ready, booked to 3400', async () => {
    const uploaded = await upload('lindner-clean');
    expect(uploaded).toMatchObject({ status: 'received', duplicateFile: false });
    cleanId = uploaded.id;
    expect(await t.drain()).toBe(2); // extract, then match

    const inv = await get(cleanId);
    expect(inv.status).toBe('ready');
    expect(inv.match?.exceptions).toEqual([]);
    expect(inv.booking?.lines).toEqual([
      {
        expenseAccount: '3400',
        vatRate: '19',
        taxKey: null,
        net: '3778.50',
        vat: '717.92',
        gross: '4496.42',
      },
    ]);
    expect(inv.events.map((e) => e.type)).toEqual(['uploaded', 'extracted', 'matched']);
  });

  it('recognises the same file uploaded twice', async () => {
    const again = await upload('lindner-clean');
    expect(again).toEqual({
      id: cleanId,
      status: 'ready',
      mediaType: 'application/pdf',
      duplicateFile: true,
    });
    expect(await t.drain()).toBe(0);
  });

  it('shows what the extraction cost, serves the PDF as a PDF, and stores it once', async () => {
    const inv = await t.http.get(`/invoices/${cleanId}`).set('X-User', 'ben');
    expect(inv.body.mediaType).toBe('application/pdf');
    expect(inv.body.usage).toEqual({
      extractor: 'rules',
      model: null,
      inputTokens: null,
      outputTokens: null,
      costUsd: null,
      latencyMs: 40,
    });

    const file = await t.http
      .get(`/invoices/${cleanId}/file`)
      .set('X-User', 'ben')
      .buffer(true)
      .parse(binary);
    expect(file.headers['content-type']).toBe('application/pdf');

    // The extract job running a second time, before the match moved the status on, neither calls
    // the extractor (which would cost money again) nor counts the extraction twice.
    const calls = t.extractor.calls;
    await t.db.tx(async (c) => {
      await c.query(`update invoices set status = 'received' where id = $1`, [cleanId]);
      await enqueue(c, 'extract', { invoiceId: cleanId });
    });
    expect(await t.drain()).toBe(1);
    expect(t.extractor.calls).toBe(calls);
    await t.db.query(`update invoices set status = 'ready' where id = $1`, [cleanId]);
    const rows = await t.db.query('select 1 from extractions where invoice_id = $1', [cleanId]);
    expect(rows.rowCount).toBe(1);
  });

  it('keeps clerks from approving, and lets an approver approve a clean invoice without a reason', async () => {
    const byClerk = await approve(cleanId, 'anna');
    expect(byClerk.status).toBe(403);
    expect(byClerk.body.code).toBe('WRONG_ROLE');

    const res = await approve(cleanId, 'ben');
    expect(res.status).toBe(200);
    expect(res.body.status).toBe('approved');
    expect(res.body.decidedBy).toBe('ben');
  });

  it('blocks a second invoice with the same number from the same supplier', async () => {
    const { id } = await upload('lindner-duplicate');
    await t.drain();
    const inv = await get(id);
    expect(inv.status).toBe('needs_review');
    expect(codes(inv)).toContain('DUPLICATE_INVOICE');

    const res = await approve(id, 'ben', 'Looks fine to me');
    expect(res.status).toBe(409);
    expect(res.body.code).toBe('BLOCKED');

    const rejected = await t.http
      .post(`/invoices/${id}/reject`)
      .set('X-User', 'ben')
      .send({ reason: 'Second copy of RE-2026-1187, already approved.' });
    expect(rejected.status).toBe(200);
    expect(rejected.body.status).toBe('rejected');
  });

  it('holds an invoice for goods not yet received, and clears it when they arrive', async () => {
    const { id } = await upload('lindner-boards');
    await t.drain();
    let inv = await get(id);
    expect(inv.status).toBe('needs_review');
    expect(inv.match?.exceptions).toEqual([
      {
        code: 'QUANTITY_NOT_RECEIVED',
        message: 'PO line 1 (Dämmplatte EPS 035, 120 mm): 80 billed, 50 received.',
        line: 1,
      },
    ]);

    const noReason = await approve(id, 'ben');
    expect(noReason.status).toBe(422);
    expect(noReason.body.code).toBe('REASON_REQUIRED');

    const receipt = await t.http
      .post('/goods-receipts')
      .set('X-User', 'anna')
      .send({
        poNumber: 'PO-2026-0102',
        lines: [{ lineNo: 1, quantity: '30' }],
        note: 'Second truck',
      });
    expect(receipt.status).toBe(201);
    expect(receipt.body.rematching).toEqual([id]);
    await t.drain();

    inv = await get(id);
    expect(inv.status).toBe('ready');
    expect((await approve(id, 'ben')).status).toBe(200);
  });

  it('lets an approver accept a price variance only with a written reason, and records it', async () => {
    const { id } = await upload('kontor-toner-price');
    await t.drain();
    const inv = await get(id);
    expect(inv.match?.exceptions).toEqual([
      {
        code: 'PRICE_VARIANCE',
        message: 'Line 2: unit price 94.50 is 6.2% above the order price 89.00 (tolerance 2%).',
        line: 2,
      },
    ]);
    expect(inv.booking?.lines.map((l) => [l.expenseAccount, l.taxKey, l.gross])).toEqual([
      ['4930', '9', '568.58'],
      ['4940', '8', '42.69'],
    ]);

    const res = await approve(id, 'ben', 'Supplier raised toner prices on 1 Dec; agreed by phone.');
    expect(res.status).toBe(200);
    const event = res.body.events.at(-1);
    expect(event).toMatchObject({ type: 'approved', actor: 'ben' });
    expect(event.data.overridden).toEqual(['PRICE_VARIANCE']);
  });

  it('enforces maker-checker and approval limits', async () => {
    const { id } = await upload('polarbyte-no-po-large', 'ben');
    await t.drain();
    expect(codes(await get(id))).toEqual(['NO_PO_REFERENCE']);

    const own = await approve(id, 'ben', 'Emergency replacement');
    expect(own.status).toBe(403);
    expect(own.body.code).toBe('SAME_PERSON');

    const res = await approve(id, 'cara', 'Emergency server replacement, ordered by phone');
    expect(res.status).toBe(200);
  });

  it("stops at the approver's limit", async () => {
    const { id } = await upload('polarbyte-large-b');
    await t.drain();
    const res = await approve(id, 'ben', 'Storage upgrade agreed in the IT budget');
    expect(res.status).toBe(403);
    expect(res.body.code).toBe('OVER_LIMIT');
    expect((await approve(id, 'cara', 'Storage upgrade agreed in the IT budget')).status).toBe(200);
  });

  it('blocks invoices from suppliers that are not on file', async () => {
    const { id } = await upload('unknown-supplier');
    await t.drain();
    const inv = await get(id);
    expect(codes(inv)).toEqual(['SUPPLIER_UNKNOWN', 'NO_PO_REFERENCE']);
    expect(inv.booking).toBeNull();
  });

  it('marks an unreadable file as failed without retrying', async () => {
    const { id } = await upload('scan');
    await t.drain();
    const inv = await get(id);
    expect(inv.status).toBe('failed');
    expect(inv.events.at(-1)).toMatchObject({ type: 'extraction_failed' });
    const health = await t.http.get('/health');
    expect(health.body.jobs.dead).toBe(1);
  });
});

describe('DATEV export', () => {
  it('exports approved invoices once, as a Windows-1252 Buchungsstapel', async () => {
    const res = await t.http
      .post('/exports/datev')
      .set('X-User', 'ben')
      .send({ from: '2026-12-01', to: '2026-12-31' });
    expect(res.status).toBe(201);
    expect(res.body).toMatchObject({
      fileName: 'EXTF_Buchungsstapel_20261201_20261231.csv',
      invoiceCount: 5,
      postingCount: 6,
    });

    const file = await t.http
      .get(`/exports/${res.body.id}/file`)
      .set('X-User', 'ben')
      .buffer(true)
      .parse((r, cb) => {
        const chunks: Buffer[] = [];
        r.on('data', (c: Buffer) => chunks.push(c));
        r.on('end', () => cb(null, Buffer.concat(chunks)));
      });
    expect(file.headers['content-type']).toContain('windows-1252');
    const text = (file.body as Buffer).toString('latin1');
    const lines = text.split('\r\n');
    expect(lines[0]).toMatch(
      /^"EXTF";700;21;"Buchungsstapel";13;\d{17};;"RE";"";"";29098;55003;20260101;4;20261201;20261231;/,
    );
    expect(lines).toContain(
      '4496,42;"H";"EUR";;;;70001;3400;"";0812;"RE-2026-1187";"070127";;"Baustoffe Lindner GmbH RE-2026-1187"',
    );
    expect(lines).toContain(
      '12495,00;"H";"EUR";;;;70003;4806;"9";0812;"INV-PB-2026-130";"070127";;"Polar Byte IT GmbH INV-PB-2026-130"',
    );

    const again = await t.http
      .post('/exports/datev')
      .set('X-User', 'ben')
      .send({ from: '2026-12-01', to: '2026-12-31' });
    expect(again.status).toBe(422);
    expect(again.body.code).toBe('NOTHING_TO_EXPORT');

    const listed = await t.http.get('/invoices?status=exported').set('X-User', 'anna');
    expect(listed.body).toHaveLength(5);
  });

  it('rejects a bad period', async () => {
    const res = await t.http
      .post('/exports/datev')
      .set('X-User', 'ben')
      .send({ from: '2026-12-31', to: '2026-12-01' });
    expect(res.status).toBe(400);
    expect(res.body.code).toBe('VALIDATION_FAILED');
  });
});
