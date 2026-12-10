import { Body, Controller, Get, Inject, Param, Post } from '@nestjs/common';
import { z } from 'zod';
import { Database } from '../db/database.js';
import { CurrentActor, requireRole, type Actor } from '../http/actor.js';
import { notFound, Problem } from '../http/problem.js';
import { validate } from '../http/validate.js';
import { recordEvent } from '../invoices/matcher.js';
import { enqueue } from '../queue/job-queue.js';

const quantity = z.string().regex(/^\d+(\.\d{1,6})?$/, 'a positive decimal string such as "30"');

const ReceiptBody = z.object({
  poNumber: z.string().min(1),
  note: z.string().max(500).optional(),
  lines: z.array(z.object({ lineNo: z.number().int().positive(), quantity })).min(1),
});

/** Suppliers, purchase orders and goods receipts: the other two legs of the three-way match. */
@Controller()
export class MasterDataController {
  constructor(@Inject(Database) private readonly db: Database) {}

  @Get('suppliers')
  async suppliers() {
    const { rows } = await this.db.query(
      `select id, name, vat_id as "vatId", creditor_account as "creditorAccount",
              default_expense_account as "defaultExpenseAccount"
       from suppliers order by name`,
    );
    return rows;
  }

  /** A purchase order with ordered, received and invoiced quantities per line. */
  @Get('purchase-orders/:number')
  async purchaseOrder(@Param('number') number: string) {
    const po = await this.db.query<{
      id: string;
      number: string;
      supplier: string;
      currency: string;
    }>(
      `select po.id, po.number, s.name as supplier, po.currency
       from purchase_orders po join suppliers s on s.id = po.supplier_id
       where upper(po.number) = upper($1)`,
      [number],
    );
    const head = po.rows[0];
    if (!head) throw notFound(`Purchase order ${number}`);
    const lines = await this.db.query(
      `select l.line_no as "lineNo", l.sku, l.description, l.quantity::float8::text as ordered,
              l.unit_price::text as "unitPrice", l.vat_rate::float8::text as "vatRate",
              l.expense_account as "expenseAccount",
              coalesce((select sum(quantity) from goods_receipts r
                        where r.po_id = l.po_id and r.line_no = l.line_no), 0)::float8::text as received,
              coalesce((select sum(b.quantity) from invoice_billed_lines b join invoices i on i.id = b.invoice_id
                        where b.po_id = l.po_id and b.line_no = l.line_no
                          and i.status in ('approved', 'exported')), 0)::float8::text as invoiced
       from purchase_order_lines l where l.po_id = $1 order by l.line_no`,
      [head.id],
    );
    return { ...head, lines: lines.rows };
  }

  /**
   * Record goods received against a purchase order, then queue a fresh match for every invoice
   * on that order that is still waiting: an invoice held for QUANTITY_NOT_RECEIVED clears itself
   * once the rest of the delivery arrives.
   */
  @Post('goods-receipts')
  async receive(@CurrentActor() actor: Actor, @Body() body: unknown) {
    requireRole(actor, 'clerk', 'record goods receipts');
    const input = validate(ReceiptBody, body);
    return this.db.tx(async (c) => {
      const po = await c.query<{ id: string }>(
        'select id from purchase_orders where upper(number) = upper($1) for update',
        [input.poNumber],
      );
      const poId = po.rows[0]?.id;
      if (!poId) throw notFound(`Purchase order ${input.poNumber}`);
      for (const line of input.lines) {
        const exists = await c.query(
          'select 1 from purchase_order_lines where po_id = $1 and line_no = $2',
          [poId, line.lineNo],
        );
        if (!exists.rowCount) {
          throw new Problem(
            422,
            'NO_SUCH_LINE',
            `Purchase order ${input.poNumber} has no line ${line.lineNo}.`,
          );
        }
        if (Number(line.quantity) <= 0) {
          throw new Problem(
            422,
            'ZERO_QUANTITY',
            `Line ${line.lineNo}: the received quantity must be above zero.`,
          );
        }
        await c.query(
          'insert into goods_receipts (po_id, line_no, quantity, received_by, note) values ($1, $2, $3, $4, $5)',
          [poId, line.lineNo, line.quantity, actor.id, input.note ?? null],
        );
      }
      const waiting = await c.query<{ id: string }>(
        `select id from invoices where po_id = $1 and status in ('ready', 'needs_review') order by id`,
        [poId],
      );
      for (const { id } of waiting.rows) {
        await enqueue(c, 'match', { invoiceId: id });
        await recordEvent(c, id, actor.id, 'rematch_requested', { reason: 'goods received' });
      }
      return {
        poNumber: input.poNumber,
        receipts: input.lines.length,
        rematching: waiting.rows.map((r) => r.id),
      };
    });
  }
}
