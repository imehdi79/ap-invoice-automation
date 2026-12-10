import { Logger } from '@nestjs/common';
import type { Job, JobQueue } from './job-queue.js';

export interface JobHandler {
  run(payload: unknown, job: Job): Promise<void>;
  /** Called once when the job is given up on (permanent error or out of attempts). */
  onDead?(payload: unknown, error: unknown): Promise<void>;
}

/**
 * Polls the queue and runs jobs with their handlers. `concurrency` loops claim independently;
 * the queue guarantees they never run the same job.
 */
export class Worker {
  private readonly log = new Logger('Worker');
  private readonly handlers = new Map<string, JobHandler>();
  private running = false;
  private loops: Promise<void>[] = [];

  constructor(
    private readonly queue: JobQueue,
    private readonly opts: { concurrency: number; pollMs: number },
  ) {}

  register(kind: string, handler: JobHandler): void {
    this.handlers.set(kind, handler);
  }

  /** Claim and run one job. False when nothing was due. */
  async runOnce(): Promise<boolean> {
    const job = await this.queue.claim();
    if (!job) return false;
    const handler = this.handlers.get(job.kind);
    try {
      if (!handler) throw new Error(`no handler for job kind "${job.kind}"`);
      await handler.run(job.payload, job);
      await this.queue.complete(job.id);
    } catch (err) {
      const outcome = await this.queue.fail(job, err);
      const message = err instanceof Error ? err.message : String(err);
      this.log.warn(`job ${job.id} (${job.kind}) failed, ${outcome}: ${message}`);
      if (outcome === 'dead' && handler?.onDead) await handler.onDead(job.payload, err);
    }
    return true;
  }

  /** Run due jobs until none is left. For tests and scripts. */
  async drain(limit = 1000): Promise<number> {
    let n = 0;
    while (n < limit && (await this.runOnce())) n++;
    return n;
  }

  start(): void {
    if (this.running) return;
    this.running = true;
    this.loops = Array.from({ length: this.opts.concurrency }, () => this.loop());
  }

  async stop(): Promise<void> {
    this.running = false;
    await Promise.all(this.loops);
  }

  private async loop(): Promise<void> {
    while (this.running) {
      let worked = false;
      try {
        worked = await this.runOnce();
      } catch (err) {
        this.log.error(`queue unavailable: ${err instanceof Error ? err.message : String(err)}`);
      }
      if (!worked) await new Promise((r) => setTimeout(r, this.opts.pollMs));
    }
  }
}
