import type { z } from 'zod';
import { Problem } from './problem.js';

/** Parse a request body or query with a zod schema, or answer 400 with every issue listed. */
export function validate<S extends z.ZodType>(schema: S, value: unknown): z.infer<S> {
  const parsed = schema.safeParse(value);
  if (parsed.success) return parsed.data;
  const issues = parsed.error.issues.map((i) => ({ path: i.path.join('.'), message: i.message }));
  throw new Problem(
    400,
    'VALIDATION_FAILED',
    issues.map((i) => (i.path ? `${i.path}: ${i.message}` : i.message)).join('; '),
    { issues },
  );
}
