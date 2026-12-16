import { createHash, randomBytes } from 'node:crypto';
import { Inject, Injectable } from '@nestjs/common';
import { CONFIG, type AppConfig } from '../config.js';
import { Database, isUniqueViolation } from '../db/database.js';
import { dec } from '../domain/decimal.js';
import { BLOCKING } from '../domain/match.js';
import { MEDIA_TYPE_NAMES, sniffMediaType, type MediaType } from '../domain/media.js';
import { requireRole, type Actor } from '../http/actor.js';
import { notFound, Problem } from '../http/problem.js';
import { enqueue } from '../queue/job-queue.js';
import {
  defaultMatchSettings,
  recordEvent,
  runMatch,
  saveMatch,
  type MatchSettings,
} from './matcher.js';
import { PENDING } from './pipeline.js';

export interface UploadedFile {
  originalname: string;
  buffer: Buffer;
  size: number;
}

const newId = () => `inv_${randomBytes(6).toString('hex')}`;

@Injectable()
export class InvoicesService {
  readonly settings: MatchSettings;

  constructor(
    @Inject(Database) private readonly db: Database,
    @Inject(CONFIG) private readonly config: AppConfig,
  ) {
    this.settings = defaultMatchSettings(config.PRICE_TOLERANCE_PERCENT);
  }

  /**
   * Store the file and queue extraction. The type is read from the file's first bytes, not from
   * its name. The same file twice returns the first upload.
   */
  async upload(actor: Actor, file: UploadedFile | undefined) {
    if (!file) {
      throw new Problem(
        400,
        'NO_FILE',
        `Send the invoice as multipart field "file" (${MEDIA_TYPE_NAMES}).`,
      );
    }
    const mediaType = sniffMediaType(file.buffer);
    if (!mediaType) {
      throw new Problem(
        415,
        'UNSUPPORTED_FILE_TYPE',
        `${file.originalname} is not a ${MEDIA_TYPE_NAMES} file. Upload the invoice as one of those four types.`,
      );
    }
    const sha256 = createHash('sha256').update(file.buffer).digest('hex');
    const existing = await this.findBySha(sha256);
    if (existing) return { ...existing, duplicateFile: true };

    const id = newId();
    try {
      await this.db.tx(async (c) => {
        await c.query(
          `insert into invoices (id, status, file_name, file_sha256, file, media_type, uploaded_by)
           values ($1, 'received', $2, $3, $4, $5, $6)`,
          [id, file.originalname, sha256, file.buffer, mediaType, actor.id],
        );
        await recordEvent(c, id, actor.id, 'uploaded', {
          fileName: file.originalname,
          mediaType,
          sha256,
        });
        await enqueue(c, 'extract', { invoiceId: id });
      });
    } catch (err) {
      if (!isUniqueViolation(err, 'invoices_file_sha256_key')) throw err;
      const raced = await this.findBySha(sha256);
      if (raced) return { ...raced, duplicateFile: true };
      throw err;
    }
    return { id, status: 'received', mediaType, duplicateFile: false };
  }

  private async findBySha(sha256: string) {
    const { rows } = await this.db.query<{ id: string; status: string; mediaType: MediaType }>(
      'select id, status, media_type as "mediaType" from invoices where file_sha256 = $1',
      [sha256],
    );
    return rows[0] ?? null;
  }

  async list(status?: string) {
    const { rows } = await this.db.query(
      `select i.id, i.status, i.file_name as "fileName", i.invoice_number as "invoiceNumber",
              to_char(i.invoice_date, 'YYYY-MM-DD') as "invoiceDate", s.name as supplier,
              i.gross_total as "grossTotal", i.uploaded_at as "uploadedAt",
              coalesce(jsonb_array_length(i.match -> 'exceptions'), 0) as "exceptionCount"
       from invoices i left join suppliers s on s.id = i.supplier_id
       where ($1::text is null or i.status = $1)
       order by i.uploaded_at desc, i.id limit 200`,
      [status ?? null],
    );
    return rows;
  }

  async get(id: string) {
    const { rows } = await this.db.query(
      `select i.id, i.status, i.file_name as "fileName", i.media_type as "mediaType",
              i.uploaded_by as "uploadedBy",
              i.uploaded_at as "uploadedAt", s.name as supplier, po.number as "poNumber",
              i.extraction, i.match, i.booking, i.decided_by as "decidedBy",
              i.decided_at as "decidedAt", i.decision_reason as "decisionReason",
              i.export_id as "exportId",
              case when x.invoice_id is null then null else jsonb_build_object(
                'extractor', x.extractor, 'model', x.model,
                'inputTokens', x.input_tokens, 'outputTokens', x.output_tokens,
                'costUsd', x.cost_usd::text, 'latencyMs', x.latency_ms
              ) end as usage
       from invoices i
       left join suppliers s on s.id = i.supplier_id
       left join purchase_orders po on po.id = i.po_id
       left join extractions x on x.invoice_id = i.id
       where i.id = $1`,
      [id],
    );
    const invoice = rows[0];
    if (!invoice) throw notFound(`Invoice ${id}`);
    const events = await this.db.query(
      `select at, actor, type, data from invoice_events where invoice_id = $1 order by id`,
      [id],
    );
    return { ...invoice, events: events.rows };
  }

  async file(id: string) {
    const { rows } = await this.db.query<{
      file_name: string;
      file: Buffer;
      media_type: MediaType;
    }>('select file_name, file, media_type from invoices where id = $1', [id]);
    const row = rows[0];
    if (!row) throw notFound(`Invoice ${id}`);
    return row;
  }

  /**
   * Approve for booking. Rules, checked in one transaction with the invoice row locked:
   * only an approver, never the person who uploaded it (maker-checker), within their approval
   * limit, no blocking exceptions, and a written reason when any other exception is open.
   * The match is computed again first, with the purchase order locked, so two approvals on one
   * order cannot both use the same received quantity.
   */
  async approve(actor: Actor, id: string, reason: string | undefined) {
    requireRole(actor, 'approver', 'approve invoices');
    await this.db.tx(async (c) => {
      const row = await this.lockPending(c, id, 'approved');
      if (row.uploaded_by === actor.id) {
        throw new Problem(
          403,
          'SAME_PERSON',
          'You uploaded this invoice, so someone else has to approve it.',
        );
      }
      if (row.po_id)
        await c.query('select id from purchase_orders where id = $1 for update', [row.po_id]);

      const outcome = await runMatch(c, id, this.settings);
      const exceptions = outcome.match.exceptions;
      const blocking = exceptions.filter((e) => BLOCKING.has(e.code));
      if (blocking.length) {
        throw new Problem(
          409,
          'BLOCKED',
          `This invoice cannot be approved: ${blocking.map((e) => e.message).join(' ')}`,
          { exceptions: blocking },
        );
      }
      const why = reason?.trim();
      if (exceptions.length && !why) {
        throw new Problem(
          422,
          'REASON_REQUIRED',
          'This invoice has open exceptions. Approve it with a reason that explains why they are acceptable, or reject it.',
          { exceptions },
        );
      }
      if (actor.approvalLimit === null || outcome.invoice.grossTotal > dec(actor.approvalLimit)) {
        throw new Problem(
          403,
          'OVER_LIMIT',
          `The gross amount is above your approval limit of ${actor.approvalLimit ?? '0.00'} EUR. Ask an approver with a higher limit.`,
        );
      }

      await saveMatch(c, id, outcome);
      try {
        await c.query(
          `update invoices set status = 'approved', decided_by = $2, decided_at = now(), decision_reason = $3
           where id = $1`,
          [id, actor.id, why ?? null],
        );
      } catch (err) {
        if (isUniqueViolation(err, 'invoices_booked_once')) {
          throw new Problem(
            409,
            'ALREADY_BOOKED',
            'Another invoice with this supplier and number is already approved.',
          );
        }
        throw err;
      }
      await recordEvent(c, id, actor.id, 'approved', {
        reason: why ?? null,
        overridden: exceptions.map((e) => e.code),
      });
    });
    return this.get(id);
  }

  async reject(actor: Actor, id: string, reason: string) {
    requireRole(actor, 'approver', 'reject invoices');
    await this.db.tx(async (c) => {
      await this.lockPending(c, id, 'rejected');
      await c.query(
        `update invoices set status = 'rejected', decided_by = $2, decided_at = now(), decision_reason = $3
         where id = $1`,
        [id, actor.id, reason],
      );
      await c.query('delete from invoice_billed_lines where invoice_id = $1', [id]);
      await recordEvent(c, id, actor.id, 'rejected', { reason });
    });
    return this.get(id);
  }

  /** Match again with today's master data, or retry a failed extraction. */
  async rematch(actor: Actor, id: string) {
    await this.db.tx(async (c) => {
      const { rows } = await c.query<{ status: string }>(
        'select status from invoices where id = $1 for update',
        [id],
      );
      const status = rows[0]?.status;
      if (!status) throw notFound(`Invoice ${id}`);
      if (status === 'failed') {
        await c.query(`update invoices set status = 'received' where id = $1`, [id]);
        await enqueue(c, 'extract', { invoiceId: id });
      } else if ((PENDING as readonly string[]).includes(status)) {
        await enqueue(c, 'match', { invoiceId: id });
      } else {
        throw new Problem(
          409,
          'NOT_PENDING',
          `Invoice ${id} is ${status}; it cannot be matched again.`,
        );
      }
      await recordEvent(c, id, actor.id, 'rematch_requested');
    });
    return { id, queued: true };
  }

  private async lockPending(
    c: import('pg').PoolClient,
    id: string,
    target: 'approved' | 'rejected',
  ): Promise<{ status: string; uploaded_by: string; po_id: string | null }> {
    const { rows } = await c.query<{ status: string; uploaded_by: string; po_id: string | null }>(
      'select status, uploaded_by, po_id from invoices where id = $1 for update',
      [id],
    );
    const row = rows[0];
    if (!row) throw notFound(`Invoice ${id}`);
    if (row.status !== 'ready' && row.status !== 'needs_review') {
      throw new Problem(
        409,
        'NOT_PENDING',
        `Invoice ${id} is ${row.status}; only invoices that are ready or need review can be ${target}.`,
      );
    }
    return row;
  }
}
