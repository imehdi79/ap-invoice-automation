import type { Client, Database } from '../db/database.js';

export interface Job {
  id: string;
  kind: string;
  payload: unknown;
  attempts: number;
  maxAttempts: number;
}

/**
 * Enqueue a job on `client`. Pass the transaction's client so the job exists if and only if the
 * change that caused it is committed: no outbox needed, the queue lives in the same database.
 */
export async function enqueue(
  client: Client,
  kind: string,
  payload: unknown,
  opts: { maxAttempts?: number; delaySeconds?: number } = {},
): Promise<string> {
  const { rows } = await client.query<{ id: string }>(
    `insert into jobs (kind, payload, max_attempts, run_after)
     values ($1, $2, $3, now() + make_interval(secs => $4)) returning id`,
    [kind, JSON.stringify(payload), opts.maxAttempts ?? 5, opts.delaySeconds ?? 0],
  );
  return rows[0]!.id;
}

/** An error that retrying will not fix: the job goes straight to dead. */
export class PermanentError extends Error {}

export class JobQueue {
  constructor(
    private readonly db: Database,
    /** A running job not finished within the lease is assumed lost and handed out again. */
    private readonly leaseSeconds = 300,
  ) {}

  /** Take the next due job, or null. Concurrent workers never get the same job (SKIP LOCKED). */
  async claim(): Promise<Job | null> {
    const { rows } = await this.db.query<{
      id: string;
      kind: string;
      payload: unknown;
      attempts: number;
      max_attempts: number;
    }>(
      `with next as (
         select id from jobs
         where (status = 'queued' and run_after <= now())
            or (status = 'running' and locked_at < now() - make_interval(secs => $1))
         order by run_after, id
         for update skip locked
         limit 1
       )
       update jobs j set status = 'running', attempts = j.attempts + 1, locked_at = now()
       from next where j.id = next.id
       returning j.id, j.kind, j.payload, j.attempts, j.max_attempts`,
      [this.leaseSeconds],
    );
    const row = rows[0];
    return row
      ? {
          id: row.id,
          kind: row.kind,
          payload: row.payload,
          attempts: row.attempts,
          maxAttempts: row.max_attempts,
        }
      : null;
  }

  async complete(id: string): Promise<void> {
    await this.db.query(
      `update jobs set status = 'done', locked_at = null, finished_at = now() where id = $1`,
      [id],
    );
  }

  /**
   * Record a failure. The job is retried with exponential backoff (2, 4, 8 ... seconds, at most
   * five minutes) until it runs out of attempts or the error is permanent; then it is dead.
   */
  async fail(job: Job, error: unknown): Promise<'retry' | 'dead'> {
    const permanent = error instanceof PermanentError;
    const message = error instanceof Error ? error.message : String(error);
    const { rows } = await this.db.query<{ status: 'queued' | 'dead' }>(
      `update jobs set
         status = case when $2 or attempts >= max_attempts then 'dead' else 'queued' end,
         run_after = now() + make_interval(secs => least(power(2, attempts), 300)),
         last_error = $3,
         locked_at = null,
         finished_at = case when $2 or attempts >= max_attempts then now() end
       where id = $1 returning status`,
      [job.id, permanent, message.slice(0, 2000)],
    );
    return rows[0]?.status === 'dead' ? 'dead' : 'retry';
  }

  /** Counts by status, for /health and tests. */
  async stats(): Promise<Record<string, number>> {
    const { rows } = await this.db.query<{ status: string; n: string }>(
      'select status, count(*) as n from jobs group by status',
    );
    return Object.fromEntries(rows.map((r) => [r.status, Number(r.n)]));
  }
}
