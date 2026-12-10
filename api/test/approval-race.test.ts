import { afterAll, beforeAll, describe, expect, it } from 'vitest';
import { pdf } from './support/fake-extractor.js';
import { startApp, type TestApp } from './support/app.js';

let t: TestApp;
beforeAll(async () => {
  t = await startApp();
});
afterAll(async () => {
  await t.close();
});

describe('two approvals racing for the same received quantity', () => {
  it('lets exactly one through; the other is re-matched and needs a reason', async () => {
    // Both invoices bill all 40 bags of cement on PO-2026-0101, and 40 arrived. Each one alone
    // matches cleanly, so both are "ready". Approving both would pay for 80 bags.
    const ids: string[] = [];
    for (const name of ['cement-a', 'cement-b']) {
      const res = await t.http
        .post('/invoices')
        .set('X-User', 'anna')
        .attach('file', pdf(name), `${name}.pdf`);
      ids.push(res.body.id);
    }
    await t.drain();
    for (const id of ids) {
      expect((await t.http.get(`/invoices/${id}`).set('X-User', 'ben')).body.status).toBe('ready');
    }

    const results = await Promise.all(
      ids.map((id, i) =>
        t.http
          .post(`/invoices/${id}/approve`)
          .set('X-User', i === 0 ? 'ben' : 'cara')
          .send({}),
      ),
    );
    const statuses = results.map((r) => r.status).sort();
    expect(statuses).toEqual([200, 422]);
    const loser = results.find((r) => r.status === 422);
    expect(loser?.body.code).toBe('REASON_REQUIRED');
    expect(loser?.body.exceptions[0].message).toBe(
      'PO line 1 (Zement CEM II 25 kg): 40 billed, 40 received, 40 already invoiced.',
    );
  });
});
