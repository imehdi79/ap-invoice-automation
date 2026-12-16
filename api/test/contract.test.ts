import { readdirSync, readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';
import { ExtractedInvoiceSchema, toInvoice } from '../src/domain/invoice.js';
import { threeWayMatch } from '../src/domain/match.js';

/**
 * The eval truth files are written by Python (evals/generate.py). Parsing them here keeps the zod
 * contract and the pydantic contract in step, and recomputing their totals checks that both
 * languages round VAT the same way.
 */
const dir = new URL('../../evals/invoices/', import.meta.url);
const files = readdirSync(dir).filter((f) => f.endsWith('.json'));
const manifest = JSON.parse(readFileSync(new URL('../manifest.json', dir), 'utf8')) as {
  id: string;
}[];

describe('extraction contract', () => {
  it('has a truth file for every case in the manifest', () => {
    expect(files.map((f) => f.replace(/\.json$/, '')).sort()).toEqual(
      manifest.map((c) => c.id).sort(),
    );
  });

  it.each(files)('%s parses and its totals add up', (file) => {
    const json: unknown = JSON.parse(readFileSync(new URL(file, dir), 'utf8'));
    const invoice = toInvoice(ExtractedInvoiceSchema.parse(json));
    const result = threeWayMatch(invoice, {
      supplier: null,
      duplicateOf: null,
      po: null,
      received: new Map(),
      invoiced: new Map(),
      extractionWarnings: [],
    });
    expect(result.exceptions.filter((e) => e.code === 'TOTALS_MISMATCH')).toEqual([]);
  });
});
