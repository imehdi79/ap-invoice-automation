import { Controller, Get, Inject } from '@nestjs/common';
import { Database } from '../db/database.js';
import { dec, divRound, fmt } from '../domain/decimal.js';

/** Cost in USD as a decimal string with 6 places, or null when no extraction had a known cost. */
const usd = (total: string | null): string | null => (total === null ? null : fmt(dec(total), 6));

/** Average cost per extraction that had a known cost, computed on exact micro-units. */
const avgUsd = (total: string | null, costed: number): string | null =>
  total === null || costed === 0 ? null : fmt(divRound(dec(total), BigInt(costed)), 6);

/**
 * How extraction performs: volume, failures, how often a person had to look, what it cost and how
 * long it took, overall and per extractor and model. One row in `extractions` is one successful
 * extraction; percentiles are computed by Postgres (`percentile_cont`, interpolated).
 */
@Controller('metrics')
export class MetricsController {
  constructor(@Inject(Database) private readonly db: Database) {}

  @Get('extraction')
  async extraction() {
    const totals = await this.db.query<{
      extractions: number;
      costed: number;
      total_cost: string | null;
      p50: number | null;
      p95: number | null;
      failed: number;
      sent_to_review: number;
    }>(
      `select count(*)::int as extractions,
              count(x.cost_usd)::int as costed,
              sum(x.cost_usd)::text as total_cost,
              round(percentile_cont(0.5) within group (order by x.latency_ms)::numeric)::int as p50,
              round(percentile_cont(0.95) within group (order by x.latency_ms)::numeric)::int as p95,
              (select count(*)::int from invoices where status = 'failed') as failed,
              count(*) filter (where exists (
                select 1 from invoice_events e
                where e.invoice_id = x.invoice_id and e.type = 'matched'
                  and e.data ->> 'status' = 'needs_review'
              ))::int as sent_to_review
       from extractions x`,
    );
    const t = totals.rows[0];
    if (!t) throw new Error('aggregate query returned no row');

    const models = await this.db.query<{
      extractor: string;
      model: string | null;
      extractions: number;
      total_cost: string | null;
      avg_latency: number;
    }>(
      `select extractor, model, count(*)::int as extractions, sum(cost_usd)::text as total_cost,
              round(avg(latency_ms))::int as avg_latency
       from extractions
       group by extractor, model
       order by count(*) desc, extractor, model nulls first`,
    );

    return {
      extractions: t.extractions,
      failed: t.failed,
      sentToReview: {
        count: t.sent_to_review,
        // A share, not money, but kept as an exact decimal string all the same: "0.5000".
        share:
          t.extractions === 0
            ? null
            : fmt(divRound(dec(String(t.sent_to_review)), BigInt(t.extractions)), 4),
      },
      totalCostUsd: usd(t.total_cost),
      avgCostUsd: avgUsd(t.total_cost, t.costed),
      latencyMs: { p50: t.p50, p95: t.p95 },
      byModel: models.rows.map((m) => ({
        extractor: m.extractor,
        model: m.model,
        extractions: m.extractions,
        totalCostUsd: usd(m.total_cost),
        avgLatencyMs: m.avg_latency,
      })),
    };
  }
}
