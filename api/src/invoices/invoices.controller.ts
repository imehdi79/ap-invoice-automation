import {
  Body,
  Controller,
  Get,
  HttpCode,
  Inject,
  Param,
  Post,
  Query,
  Res,
  UploadedFile,
  UseInterceptors,
} from '@nestjs/common';
import { FileInterceptor } from '@nestjs/platform-express';
import type { Response } from 'express';
import { z } from 'zod';
import { CurrentActor, type Actor } from '../http/actor.js';
import { validate } from '../http/validate.js';
import { InvoicesService, type UploadedFile as File } from './invoices.service.js';

const STATUSES = [
  'received',
  'ready',
  'needs_review',
  'approved',
  'rejected',
  'exported',
  'failed',
] as const;
const ListQuery = z.object({ status: z.enum(STATUSES).optional() });
const ApproveBody = z.object({ reason: z.string().max(1000).optional() }).default({});
const RejectBody = z.object({ reason: z.string().trim().min(3).max(1000) });

@Controller('invoices')
export class InvoicesController {
  constructor(@Inject(InvoicesService) private readonly invoices: InvoicesService) {}

  @Post()
  @UseInterceptors(FileInterceptor('file'))
  async upload(
    @CurrentActor() actor: Actor,
    @UploadedFile() file: File | undefined,
    @Res({ passthrough: true }) res: Response,
  ) {
    const result = await this.invoices.upload(actor, file);
    res.status(result.duplicateFile ? 200 : 201);
    return result;
  }

  @Get()
  list(@Query() query: unknown) {
    return this.invoices.list(validate(ListQuery, query).status);
  }

  @Get(':id')
  get(@Param('id') id: string) {
    return this.invoices.get(id);
  }

  @Get(':id/file')
  async file(@Param('id') id: string, @Res() res: Response) {
    const { file_name, file, media_type } = await this.invoices.file(id);
    res
      .type(media_type)
      .setHeader('Content-Disposition', `inline; filename="${file_name.replace(/"/g, '')}"`)
      .send(file);
  }

  @Post(':id/approve')
  @HttpCode(200)
  approve(@CurrentActor() actor: Actor, @Param('id') id: string, @Body() body: unknown) {
    return this.invoices.approve(actor, id, validate(ApproveBody, body ?? {}).reason);
  }

  @Post(':id/reject')
  @HttpCode(200)
  reject(@CurrentActor() actor: Actor, @Param('id') id: string, @Body() body: unknown) {
    return this.invoices.reject(actor, id, validate(RejectBody, body).reason);
  }

  @Post(':id/rematch')
  @HttpCode(202)
  rematch(@CurrentActor() actor: Actor, @Param('id') id: string) {
    return this.invoices.rematch(actor, id);
  }
}
