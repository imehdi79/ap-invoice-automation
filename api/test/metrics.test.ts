import { afterAll, beforeAll, describe, expect, it } from 'vitest';
import { pdf, png, type FakeUsage } from './support/fake-extractor.js';
import { startApp, type TestApp } from './support/app.js';

let t: TestApp;
beforeAll(async () => {
  t = await startApp();
});
afterAll(async () => {
  await t.close();
});

async function upload(file: Buffer, name: string) {
  const res = await t.http.post('/invoices').set('X-User', 'anna').attach('file', file, name);
  expect(res.status).toBe(201);
  return res.body.id as string;
}

const sonnet: FakeUsage = { extractor: 'claude', model: 'claude-sonnet-4-5' };

describe('GET /metrics/extraction', () => {
  it('answers with zeros and nulls before anything was extracted', async () => {
    const res = await t.http.get('/metrics/extraction').set('X-User', 'anna');
    expect(res.status).toBe(200);
    expect(res.body).toEqual({
      extractions: 0,
      failed: 0,
      sentToReview: { count: 0, share: null },
      totalCostUsd: null,
      avgCostUsd: null,
      latencyMs: { p50: null, p95: null },
      byModel: [],
    });
  });

  it('counts, sums cost exactly and takes percentiles over a known set', async () => {
    const clean = await upload(
      pdf('lindner-clean', '', { ...sonnet, tokens: [2400, 610], cost: '0.012345', latency: 100 }),
      'clean.pdf',
    );
    await upload(
      pdf('lindner-boards', '', { ...sonnet, tokens: [2100, 380], cost: '0.000005', latency: 200 }),
      'boards.pdf',
    );
    await upload(
      png('unknown-supplier', '', {
        extractor: 'openai',
        model: 'gpt-5-mini',
        tokens: [900, 200],
        cost: '0.1',
        latency: 1000,
      }),
      'receipt.png',
    );
    await upload(pdf('kontor-toner-price', '', { latency: 300 }), 'toner.pdf');
    await upload(pdf('scan'), 'scan.pdf');
    await t.drain();

    const inv = await t.http.get(`/invoices/${clean}`).set('X-User', 'ben');
    expect(inv.body.usage).toEqual({
      extractor: 'claude',
      model: 'claude-sonnet-4-5',
      inputTokens: 2400,
      outputTokens: 610,
      costUsd: '0.012345',
      latencyMs: 100,
    });

    const res = await t.http.get('/metrics/extraction').set('X-User', 'cara');
    expect(res.status).toBe(200);
    // Latencies 100, 200, 300, 1000: p50 = 250, p95 = 300 + 0.85 * 700 = 895.
    // Cost 0.012345 + 0.000005 + 0.1 = 0.11235 over three extractions with a cost.
    // boards (goods missing), the unknown supplier and the toner price go to a reviewer.
    expect(res.body).toEqual({
      extractions: 4,
      failed: 1,
      sentToReview: { count: 3, share: '0.7500' },
      totalCostUsd: '0.112350',
      avgCostUsd: '0.037450',
      latencyMs: { p50: 250, p95: 895 },
      byModel: [
        {
          extractor: 'claude',
          model: 'claude-sonnet-4-5',
          extractions: 2,
          totalCostUsd: '0.012350',
          avgLatencyMs: 150,
        },
        {
          extractor: 'openai',
          model: 'gpt-5-mini',
          extractions: 1,
          totalCostUsd: '0.100000',
          avgLatencyMs: 1000,
        },
        { extractor: 'rules', model: null, extractions: 1, totalCostUsd: null, avgLatencyMs: 300 },
      ],
    });
  });

  it('needs a known user, like every other endpoint', async () => {
    const res = await t.http.get('/metrics/extraction');
    expect(res.status).toBe(401);
  });
});
