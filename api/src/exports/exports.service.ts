import { Inject, Injectable } from '@nestjs/common';
import { CONFIG, type AppConfig } from '../config.js';
import { Database } from '../db/database.js';
import type { BookingProposal } from '../domain/booking.js';
import { buildBuchungsstapel, DatevError, type DatevFile } from '../domain/datev.js';
import { requireRole, type Actor } from '../http/actor.js';
import { notFound, Problem } from '../http/problem.js';
import { recordEvent } from '../invoices/matcher.js';

@Injectable()
export class ExportsService {
  constructor(
    @Inject(Database) private readonly db: Database,
    @Inject(CONFIG) private readonly config: AppConfig,
  ) {}

  /**
   * Export every approved invoice dated in the period as one DATEV Buchungsstapel, and mark them
   * exported in the same transaction: an invoice lands in exactly one export file.
   */
  async createDatevExport(actor: Actor, from: string, to: string) {
    requireRole(actor, 'approver', 'export to DATEV');
    return this.db.tx(async (c) => {
      const { rows } = await c.query<{ id: string; booking: BookingProposal }>(
        `select id, booking from invoices
         where status = 'approved' and invoice_date between $1 and $2
         order by invoice_date, id for update`,
        [from, to],
      );
      if (!rows.length) {
        throw new Problem(
          422,
          'NOTHING_TO_EXPORT',
          `There are no approved invoices dated ${from} to ${to}.`,
        );
      }

      let file: DatevFile;
      try {
        file = buildBuchungsstapel({
          settings: {
            consultantNumber: this.config.DATEV_CONSULTANT_NUMBER,
            clientNumber: this.config.DATEV_CLIENT_NUMBER,
            fiscalYearStartMonth: this.config.DATEV_FISCAL_YEAR_START_MONTH,
            accountLength: this.config.DATEV_ACCOUNT_LENGTH,
            chart: '03',
          },
          from,
          to,
          createdAt: new Date(),
          label: `ER ${from}..${to}`,
          bookings: rows.map((r) => r.booking),
        });
      } catch (err) {
        if (err instanceof DatevError) throw new Problem(422, 'DATEV_REJECTED', err.message);
        throw err;
      }

      const inserted = await c.query<{ id: string }>(
        `insert into datev_exports (period_from, period_to, file_name, content, invoice_count, posting_count, created_by)
         values ($1, $2, $3, $4, $5, $6, $7) returning id`,
        [from, to, file.fileName, file.content, rows.length, file.postings, actor.id],
      );
      const exportId = inserted.rows[0]!.id;
      const ids = rows.map((r) => r.id);
      await c.query(`update invoices set status = 'exported', export_id = $2 where id = any($1)`, [
        ids,
        exportId,
      ]);
      for (const id of ids) await recordEvent(c, id, actor.id, 'exported', { exportId });

      return {
        id: exportId,
        fileName: file.fileName,
        invoiceCount: rows.length,
        postingCount: file.postings,
        invoiceIds: ids,
      };
    });
  }

  async list() {
    const { rows } = await this.db.query(
      `select id, to_char(period_from, 'YYYY-MM-DD') as "from", to_char(period_to, 'YYYY-MM-DD') as "to",
              file_name as "fileName", invoice_count as "invoiceCount", posting_count as "postingCount",
              created_by as "createdBy", created_at as "createdAt"
       from datev_exports order by id desc limit 100`,
    );
    return rows;
  }

  async file(id: string) {
    const { rows } = await this.db.query<{ file_name: string; content: Buffer }>(
      'select file_name, content from datev_exports where id = $1',
      [id],
    );
    const row = rows[0];
    if (!row) throw notFound(`Export ${id}`);
    return row;
  }
}
