import { z } from 'zod';

const bool = z.enum(['true', 'false', '1', '0']).transform((v) => v === 'true' || v === '1');

const ConfigSchema = z.object({
  DATABASE_URL: z.string().min(1),
  PORT: z.coerce.number().int().default(3000),
  /** Base URL of the Python extractor service. */
  EXTRACTOR_URL: z.url().default('http://localhost:8000'),
  EXTRACTOR_TIMEOUT_MS: z.coerce.number().int().positive().default(90_000),
  MIGRATE_ON_START: bool.default(true),
  /** Load the demo users, suppliers and purchase orders on start (docker compose sets this). */
  SEED_DEMO_DATA: bool.default(false),
  WORKER_ENABLED: bool.default(true),
  WORKER_CONCURRENCY: z.coerce.number().int().min(1).max(16).default(2),
  WORKER_POLL_MS: z.coerce.number().int().min(50).default(500),
  MAX_UPLOAD_MB: z.coerce.number().positive().default(10),
  /** How far an invoice unit price may exceed the PO price before it needs review, in percent. */
  PRICE_TOLERANCE_PERCENT: z
    .string()
    .regex(/^\d+(\.\d+)?$/)
    .default('2'),
  DATEV_CONSULTANT_NUMBER: z.coerce.number().int().min(1001).max(9_999_999).default(1001),
  DATEV_CLIENT_NUMBER: z.coerce.number().int().min(1).max(99_999).default(1),
  DATEV_FISCAL_YEAR_START_MONTH: z.coerce.number().int().min(1).max(12).default(1),
  DATEV_ACCOUNT_LENGTH: z.coerce.number().int().min(4).max(8).default(4),
});

export type AppConfig = z.infer<typeof ConfigSchema>;

export function loadConfig(env: Record<string, string | undefined> = process.env): AppConfig {
  const parsed = ConfigSchema.safeParse(env);
  if (!parsed.success) {
    const issues = parsed.error.issues.map((i) => `${i.path.join('.')}: ${i.message}`).join('; ');
    throw new Error(`Invalid configuration: ${issues}`);
  }
  return parsed.data;
}

export const CONFIG = Symbol('CONFIG');
