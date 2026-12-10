import pg from 'pg';
import { MIGRATIONS } from './migrations.js';

export type Client = pg.PoolClient | pg.Pool;

/** A pg pool with a transaction helper. Numerics come back as strings, which the domain wants. */
export class Database {
  constructor(readonly pool: pg.Pool) {}

  static connect(url: string, max = 10): Database {
    return new Database(new pg.Pool({ connectionString: url, max }));
  }

  query<R extends pg.QueryResultRow>(sql: string, params: unknown[] = []) {
    return this.pool.query<R>(sql, params);
  }

  /** Run `fn` in one transaction; roll back if it throws. */
  async tx<T>(fn: (client: pg.PoolClient) => Promise<T>): Promise<T> {
    const client = await this.pool.connect();
    try {
      await client.query('begin');
      const result = await fn(client);
      await client.query('commit');
      return result;
    } catch (err) {
      await client.query('rollback');
      throw err;
    } finally {
      client.release();
    }
  }

  close(): Promise<void> {
    return this.pool.end();
  }
}

/** Apply pending migrations. Safe to run on every start: an advisory lock serializes runners. */
export async function migrate(db: Database): Promise<string[]> {
  return db.tx(async (c) => {
    await c.query('select pg_advisory_xact_lock(4242)');
    await c.query(
      'create table if not exists schema_migrations (version text primary key, applied_at timestamptz not null default now())',
    );
    const { rows } = await c.query<{ version: string }>('select version from schema_migrations');
    const done = new Set(rows.map((r) => r.version));
    const applied: string[] = [];
    for (const m of MIGRATIONS) {
      if (done.has(m.version)) continue;
      await c.query(m.sql);
      await c.query('insert into schema_migrations (version) values ($1)', [m.version]);
      applied.push(m.version);
    }
    return applied;
  });
}

/** True when the error is a unique violation on the given index or constraint. */
export function isUniqueViolation(err: unknown, constraint: string): boolean {
  const e = err as { code?: string; constraint?: string };
  return e.code === '23505' && e.constraint === constraint;
}
