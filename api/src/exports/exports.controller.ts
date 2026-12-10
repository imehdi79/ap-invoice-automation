import { Body, Controller, Get, Inject, Param, Post, Res } from '@nestjs/common';
import type { Response } from 'express';
import { z } from 'zod';
import { CurrentActor, type Actor } from '../http/actor.js';
import { validate } from '../http/validate.js';
import { ExportsService } from './exports.service.js';

const ExportBody = z
  .object({ from: z.iso.date(), to: z.iso.date() })
  .refine((b) => b.from <= b.to, { message: '"from" must not be after "to"', path: ['from'] });

@Controller('exports')
export class ExportsController {
  constructor(@Inject(ExportsService) private readonly exports: ExportsService) {}

  @Post('datev')
  create(@CurrentActor() actor: Actor, @Body() body: unknown) {
    const { from, to } = validate(ExportBody, body);
    return this.exports.createDatevExport(actor, from, to);
  }

  @Get()
  list() {
    return this.exports.list();
  }

  @Get(':id/file')
  async file(@Param('id') id: string, @Res() res: Response) {
    const { file_name, content } = await this.exports.file(id);
    res
      .type('text/csv; charset=windows-1252')
      .setHeader('Content-Disposition', `attachment; filename="${file_name}"`)
      .send(content);
  }
}
