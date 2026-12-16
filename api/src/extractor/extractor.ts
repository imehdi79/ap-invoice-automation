import { ExtractionResultSchema, type ExtractionResult } from '../domain/invoice.js';
import type { MediaType } from '../domain/media.js';
import { PermanentError } from '../queue/job-queue.js';

/**
 * Turns an invoice file (a PDF or a photo) into structured invoice data. The Python service in
 * `extractor/` is the real one.
 */
export abstract class Extractor {
  abstract extract(fileName: string, file: Buffer, mediaType: MediaType): Promise<ExtractionResult>;
}

/**
 * Calls `POST {EXTRACTOR_URL}/extract`. A 4xx means this file will never extract (not an invoice,
 * unreadable, a type it does not take): that is a PermanentError, so the job is not retried.
 * Timeouts, 5xx and network errors are thrown as ordinary errors and retried with backoff.
 */
export class HttpExtractor extends Extractor {
  constructor(
    private readonly baseUrl: string,
    private readonly timeoutMs: number,
  ) {
    super();
  }

  async extract(fileName: string, file: Buffer, mediaType: MediaType): Promise<ExtractionResult> {
    const form = new FormData();
    form.append('file', new Blob([new Uint8Array(file)], { type: mediaType }), fileName);
    const res = await fetch(new URL('/extract', this.baseUrl), {
      method: 'POST',
      body: form,
      signal: AbortSignal.timeout(this.timeoutMs),
    });
    const body: unknown = await res.json().catch(() => null);
    if (res.status >= 400 && res.status < 500) {
      const detail = (body as { detail?: unknown } | null)?.detail;
      throw new PermanentError(
        `The extractor could not read this file (${res.status}): ${typeof detail === 'string' ? detail : 'no detail'}`,
      );
    }
    if (!res.ok) throw new Error(`Extractor answered ${res.status}`);
    const parsed = ExtractionResultSchema.safeParse(body);
    if (!parsed.success) {
      throw new PermanentError(
        `The extractor returned data that does not fit the contract: ${parsed.error.message}`,
      );
    }
    return parsed.data;
  }
}
