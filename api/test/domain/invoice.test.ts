import { describe, expect, it } from 'vitest';
import { ExtractionResultSchema } from '../../src/domain/invoice.js';

const invoice = {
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
      quantity: '2',
      unitPrice: '1.20',
      vatRate: '10',
      netAmount: '2.40',
    },
  ],
  netTotal: '2.40',
  vatTotal: '0.24',
  grossTotal: '2.64',
};

const result = (over: Record<string, unknown> = {}, usage: Record<string, unknown> = {}) => ({
  invoice,
  extractor: 'openai',
  model: 'gpt-5-mini',
  warnings: [],
  usage: { inputTokens: 1200, outputTokens: 300, costUsd: '0.000960', latencyMs: 2140, ...usage },
  ...over,
});

describe('ExtractionResultSchema', () => {
  it('takes the openai extractor with its usage', () => {
    expect(ExtractionResultSchema.parse(result()).usage.costUsd).toBe('0.000960');
  });

  it('takes the rules extractor with null tokens and cost', () => {
    const parsed = ExtractionResultSchema.safeParse(
      result(
        { extractor: 'rules', model: null },
        { inputTokens: null, outputTokens: null, costUsd: null, latencyMs: 12 },
      ),
    );
    expect(parsed.success).toBe(true);
  });

  it.each([
    ['a float cost', { costUsd: 0.00096 }],
    ['a cost in scientific notation', { costUsd: '9.6e-4' }],
    ['fractional tokens', { inputTokens: 12.5 }],
    ['negative tokens', { outputTokens: -1 }],
    ['a fractional latency', { latencyMs: 2140.5 }],
    ['a missing latency', { latencyMs: undefined }],
  ])('rejects %s', (_, usage) => {
    expect(ExtractionResultSchema.safeParse(result({}, usage)).success).toBe(false);
  });

  it('rejects an unknown extractor and a missing usage', () => {
    expect(ExtractionResultSchema.safeParse(result({ extractor: 'gemini' })).success).toBe(false);
    expect(ExtractionResultSchema.safeParse(result({ usage: undefined })).success).toBe(false);
  });
});
