import {
  Catch,
  HttpException,
  Logger,
  type ArgumentsHost,
  type ExceptionFilter,
} from '@nestjs/common';
import type { Response } from 'express';

/**
 * An error the client can act on, sent as RFC 9457 problem+json with a stable `code`.
 * Messages say what happened and what to do next; they never contain internals.
 */
export class Problem extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    readonly detail: string,
    readonly extra: Record<string, unknown> = {},
  ) {
    super(detail);
  }
}

const TITLES: Record<number, string> = {
  400: 'Bad Request',
  401: 'Unauthorized',
  403: 'Forbidden',
  404: 'Not Found',
  409: 'Conflict',
  413: 'Payload Too Large',
  415: 'Unsupported Media Type',
  422: 'Unprocessable Content',
  500: 'Internal Server Error',
};

@Catch()
export class ProblemFilter implements ExceptionFilter {
  private readonly log = new Logger('ProblemFilter');

  catch(err: unknown, host: ArgumentsHost): void {
    const res = host.switchToHttp().getResponse<Response>();
    let status = 500;
    let body: Record<string, unknown>;
    if (err instanceof Problem) {
      status = err.status;
      body = { code: err.code, detail: err.detail, ...err.extra };
    } else if (err instanceof HttpException) {
      status = err.getStatus();
      const response = err.getResponse();
      const message =
        typeof response === 'string' ? response : (response as { message?: unknown }).message;
      const detail = Array.isArray(message)
        ? message.map(String).join('; ')
        : typeof message === 'string'
          ? message
          : err.message;
      body = { code: `HTTP_${status}`, detail };
    } else {
      this.log.error(err instanceof Error ? (err.stack ?? err.message) : String(err));
      body = { code: 'INTERNAL', detail: 'Something went wrong on our side. Try again.' };
    }
    res
      .status(status)
      .type('application/problem+json')
      .json({ type: 'about:blank', title: TITLES[status] ?? 'Error', status, ...body });
  }
}

export const notFound = (what: string) => new Problem(404, 'NOT_FOUND', `${what} does not exist.`);
