import { afterAll, beforeAll, beforeEach, describe, expect, it } from 'vitest';
import { Database } from '../src/db/database.js';
import { enqueue, JobQueue, PermanentError } from '../src/queue/job-queue.js';
import { Worker } from '../src/queue/worker.js';
import { createTestDatabase } from './support/db.js';

let db: Database;
let drop: () => Promise<void>;

beforeAll(async () => {
  const created = await createTestDatabase();
  drop = created.drop;
  db = Database.connect(created.url, 12);
});
afterAll(async () => {
  await db.close();
  await drop();
});
beforeEach(async () => {
  await db.query('truncate jobs');
});

const makeDue = () => db.query(`update jobs set run_after = now() where status = 'queued'`);

describe('JobQueue', () => {
  it('never hands the same job to two workers', async () => {
    for (let i = 0; i < 50; i++) await enqueue(db.pool, 'noop', { i });
    const queue = new JobQueue(db);
    const claimed: string[] = [];
    await Promise.all(
      Array.from({ length: 10 }, async () => {
        for (let job = await queue.claim(); job; job = await queue.claim()) claimed.push(job.id);
      }),
    );
    expect(claimed).toHaveLength(50);
    expect(new Set(claimed).size).toBe(50);
  });

  it('retries with growing backoff, then gives up', async () => {
    await enqueue(db.pool, 'flaky', {}, { maxAttempts: 3 });
    const queue = new JobQueue(db);
    const outcomes: string[] = [];
    const delays: number[] = [];
    for (let i = 0; i < 3; i++) {
      await makeDue();
      const job = await queue.claim();
      expect(job?.attempts).toBe(i + 1);
      outcomes.push(await queue.fail(job!, new Error('upstream timeout')));
      const { rows } = await db.query<{ delay: number }>(
        `select extract(epoch from run_after - now())::int as delay from jobs`,
      );
      delays.push(rows[0]!.delay);
    }
    expect(outcomes).toEqual(['retry', 'retry', 'dead']);
    expect(delays[0]).toBeGreaterThanOrEqual(1);
    expect(delays[1]).toBeGreaterThan(delays[0]!);
    const { rows } = await db.query<{ status: string; last_error: string }>(
      'select status, last_error from jobs',
    );
    expect(rows[0]).toEqual({ status: 'dead', last_error: 'upstream timeout' });
  });

  it('sends a permanent error straight to dead', async () => {
    await enqueue(db.pool, 'bad', {});
    const queue = new JobQueue(db);
    const job = await queue.claim();
    expect(await queue.fail(job!, new PermanentError('not a PDF'))).toBe('dead');
  });

  it('hands out a running job again when its lease has expired', async () => {
    await enqueue(db.pool, 'slow', {});
    const queue = new JobQueue(db, 60);
    const first = await queue.claim();
    expect(await queue.claim()).toBeNull(); // still leased
    await db.query(`update jobs set locked_at = now() - interval '2 minutes'`);
    const again = await queue.claim();
    expect(again?.id).toBe(first?.id);
    expect(again?.attempts).toBe(2);
  });
});

describe('Worker', () => {
  it('runs handlers, and calls onDead once when a job is given up', async () => {
    const queue = new JobQueue(db);
    const worker = new Worker(queue, { concurrency: 1, pollMs: 10 });
    const seen: unknown[] = [];
    const dead: string[] = [];
    worker.register('ok', { run: async (p) => void seen.push(p) });
    worker.register('broken', {
      run: () => Promise.reject(new PermanentError('cannot parse')),
      onDead: async (_p, err) => void dead.push((err as Error).message),
    });
    await enqueue(db.pool, 'ok', { n: 1 });
    await enqueue(db.pool, 'broken', {});
    await enqueue(db.pool, 'unknown-kind', {}, { maxAttempts: 1 });

    expect(await worker.drain()).toBe(3);
    expect(seen).toEqual([{ n: 1 }]);
    expect(dead).toEqual(['cannot parse']);
    expect(await queue.stats()).toEqual({ done: 1, dead: 2 });
  });

  it('processes a backlog with several loops and stops cleanly', async () => {
    const queue = new JobQueue(db);
    const worker = new Worker(queue, { concurrency: 4, pollMs: 10 });
    let count = 0;
    worker.register('tick', { run: async () => void count++ });
    for (let i = 0; i < 40; i++) await enqueue(db.pool, 'tick', {});
    worker.start();
    for (let i = 0; i < 200 && count < 40; i++) await new Promise((r) => setTimeout(r, 20));
    await worker.stop();
    expect(count).toBe(40);
    expect(await queue.stats()).toEqual({ done: 40 });
  });
});
