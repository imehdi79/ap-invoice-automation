import { z } from 'zod';
import type { Database } from '../db/database.js';
import type { MediaType } from '../domain/media.js';
import type { Extractor } from '../extractor/extractor.js';
import { enqueue } from '../queue/job-queue.js';
import type { Worker } from '../queue/worker.js';
import { recordEvent, runMatch, saveMatch, type MatchSettings } from './matcher.js';

const Payload = z.object({ invoiceId: z.string().min(1) });

/** Invoice statuses a match may (re)compute. Decided invoices are never touched again. */
export const PENDING = ['received', 'ready', 'needs_review'] as const;

/**
 * The two pipeline steps. Each is idempotent: a job that runs twice (a retry after a crash, or
 * a re-match requested while one is queued) checks the invoice status first and leaves decided
 * invoices alone.
 *
 *   upload -> [extract] -> [match] -> ready | needs_review -> approve | reject -> export
 */
export function registerPipeline(
  worker: Worker,
  deps: { db: Database; extractor: Extractor; settings: MatchSettings },
): void {
  const { db, extractor, settings } = deps;

  worker.register('extract', {
    async run(payload) {
      const { invoiceId } = Payload.parse(payload);
      const { rows } = await db.query<{
        status: string;
        file_name: string;
        file: Buffer;
        media_type: MediaType;
        extracted: boolean;
      }>(
        `select status, file_name, file, media_type, extraction is not null as extracted
         from invoices where id = $1`,
        [invoiceId],
      );
      const row = rows[0];
      // Already extracted (the job ran twice): calling the model again would cost money for nothing.
      if (!row || row.status !== 'received' || row.extracted) return;

      const result = await extractor.extract(row.file_name, row.file, row.media_type);

      await db.tx(async (c) => {
        const updated = await c.query(
          `update invoices set extraction = $2, invoice_number = $3, invoice_date = $4, gross_total = $5
           where id = $1 and status = 'received' and extraction is null`,
          [
            invoiceId,
            JSON.stringify(result),
            result.invoice.invoiceNumber,
            result.invoice.invoiceDate,
            result.invoice.grossTotal,
          ],
        );
        if (updated.rowCount === 0) return;
        const { usage } = result;
        await c.query(
          `insert into extractions
             (invoice_id, extractor, model, input_tokens, output_tokens, cost_usd, latency_ms)
           values ($1, $2, $3, $4, $5, $6, $7)
           on conflict (invoice_id) do nothing`,
          [
            invoiceId,
            result.extractor,
            result.model,
            usage.inputTokens,
            usage.outputTokens,
            usage.costUsd,
            usage.latencyMs,
          ],
        );
        await recordEvent(c, invoiceId, 'system', 'extracted', {
          extractor: result.extractor,
          model: result.model,
          warnings: result.warnings,
          usage,
        });
        await enqueue(c, 'match', { invoiceId });
      });
    },

    async onDead(payload, error) {
      const { invoiceId } = Payload.parse(payload);
      await db.tx(async (c) => {
        const updated = await c.query(
          `update invoices set status = 'failed' where id = $1 and status = 'received'`,
          [invoiceId],
        );
        if (updated.rowCount === 0) return;
        await recordEvent(c, invoiceId, 'system', 'extraction_failed', {
          error: error instanceof Error ? error.message : String(error),
        });
      });
    },
  });

  worker.register('match', {
    async run(payload) {
      const { invoiceId } = Payload.parse(payload);
      await db.tx(async (c) => {
        const { rows } = await c.query<{ status: string; has_extraction: boolean }>(
          'select status, extraction is not null as has_extraction from invoices where id = $1 for update',
          [invoiceId],
        );
        const row = rows[0];
        if (!row?.has_extraction || !(PENDING as readonly string[]).includes(row.status)) return;
        const outcome = await runMatch(c, invoiceId, settings);
        await saveMatch(c, invoiceId, outcome);
        await recordEvent(c, invoiceId, 'system', 'matched', {
          status: outcome.status,
          exceptions: outcome.match.exceptions.map((e) => e.code),
        });
      });
    },
  });
}
