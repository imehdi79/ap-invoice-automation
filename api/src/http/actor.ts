import {
  createParamDecorator,
  Inject,
  Injectable,
  type CanActivate,
  type ExecutionContext,
} from '@nestjs/common';
import type { Request } from 'express';
import { Database } from '../db/database.js';
import { Problem } from './problem.js';

export interface Actor {
  id: string;
  name: string;
  role: 'clerk' | 'approver';
  /** Decimal string, null for clerks. */
  approvalLimit: string | null;
}

type WithActor = Request & { actor?: Actor };

/**
 * Demo authentication: the `X-User` header names a seeded user (anna, ben, cara).
 * A real deployment puts an identity provider in front and maps its subject to a user row;
 * nothing below this guard would change.
 */
@Injectable()
export class ActorGuard implements CanActivate {
  constructor(@Inject(Database) private readonly db: Database) {}

  async canActivate(ctx: ExecutionContext): Promise<boolean> {
    const req = ctx.switchToHttp().getRequest<WithActor>();
    if (req.path === '/health') return true;
    const id = req.header('x-user');
    if (!id) throw new Problem(401, 'NO_USER', 'Send the X-User header (anna, ben or cara).');
    const { rows } = await this.db.query<{
      id: string;
      name: string;
      role: Actor['role'];
      approval_limit: string | null;
    }>('select id, name, role, approval_limit from users where id = $1', [id]);
    const row = rows[0];
    if (!row) throw new Problem(401, 'UNKNOWN_USER', `There is no user "${id}".`);
    req.actor = { id: row.id, name: row.name, role: row.role, approvalLimit: row.approval_limit };
    return true;
  }
}

export const CurrentActor = createParamDecorator((_: unknown, ctx: ExecutionContext): Actor => {
  const actor = ctx.switchToHttp().getRequest<WithActor>().actor;
  if (!actor) throw new Problem(401, 'NO_USER', 'Send the X-User header (anna, ben or cara).');
  return actor;
});

const withArticle = (role: Actor['role']) => (role === 'approver' ? 'an approver' : 'a clerk');

export function requireRole(actor: Actor, role: Actor['role'], action: string): void {
  if (actor.role !== role) {
    throw new Problem(
      403,
      'WRONG_ROLE',
      `Only ${withArticle(role)} can ${action}; ${actor.id} is ${withArticle(actor.role)}.`,
    );
  }
}
