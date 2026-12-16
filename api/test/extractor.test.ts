import { afterEach, describe, expect, it, vi } from 'vitest';
import { HttpExtractor } from '../src/extractor/extractor.js';
import { PermanentError } from '../src/queue/job-queue.js';

/** The HTTP client against a stubbed fetch: nothing leaves the process. */
afterEach(() => {
  vi.unstubAllGlobals();
});

const answer = {
  invoice: {
    invoiceNumber: 'R-1',
    invoiceDate: '2026-12-08',
    dueDate: null,
    supplierName: 'Bar Centrale Srl',
    supplierVatId: null,
    supplierIban: null,
    poNumber: null,
    currency: 'EUR',
    lines: [
      {
        sku: null,
        description: 'Caffè',
        quantity: '1',
        unitPrice: '1.20',
        vatRate: '10',
        netAmount: '1.20',
      },
    ],
    netTotal: '1.20',
    vatTotal: '0.12',
    grossTotal: '1.32',
  },
  extractor: 'claude',
  model: 'claude-sonnet-4-5',
  warnings: [],
  usage: { inputTokens: 1500, outputTokens: 220, costUsd: '0.007800', latencyMs: 3100 },
};

describe('HttpExtractor', () => {
  it('sends the file with its media type as the part content type', async () => {
    const fetch = vi.fn((_url: URL, _init: RequestInit) => Promise.resolve(Response.json(answer)));
    vi.stubGlobal('fetch', fetch);
    const result = await new HttpExtractor('http://extractor.test', 1000).extract(
      'scontrino.jpg',
      Buffer.from([0xff, 0xd8, 0xff, 0xe0]),
      'image/jpeg',
    );
    expect(result.usage.costUsd).toBe('0.007800');
    const body = fetch.mock.calls[0]?.[1].body as FormData;
    const part = body.get('file') as File;
    expect(part.type).toBe('image/jpeg');
    expect(part.name).toBe('scontrino.jpg');
  });

  it('treats a 415 from the extractor as permanent', async () => {
    vi.stubGlobal('fetch', () =>
      Promise.resolve(Response.json({ detail: 'unsupported file type' }, { status: 415 })),
    );
    await expect(
      new HttpExtractor('http://extractor.test', 1000).extract(
        'x.pdf',
        Buffer.from('%PDF-'),
        'application/pdf',
      ),
    ).rejects.toBeInstanceOf(PermanentError);
  });
});
