import {
  Controller,
  Get,
  Inject,
  Injectable,
  Module,
  type DynamicModule,
  type OnApplicationBootstrap,
  type OnApplicationShutdown,
} from '@nestjs/common';
import { APP_FILTER, APP_GUARD } from '@nestjs/core';
import { MulterModule } from '@nestjs/platform-express';
import { CONFIG, type AppConfig } from './config.js';
import { Database, migrate } from './db/database.js';
import { seed } from './db/seed.js';
import { ExportsController } from './exports/exports.controller.js';
import { ExportsService } from './exports/exports.service.js';
import { Extractor, HttpExtractor } from './extractor/extractor.js';
import { ActorGuard } from './http/actor.js';
import { ProblemFilter } from './http/problem.js';
import { InvoicesController } from './invoices/invoices.controller.js';
import { InvoicesService } from './invoices/invoices.service.js';
import { registerPipeline } from './invoices/pipeline.js';
import { MasterDataController } from './master-data/master-data.controller.js';
import { MetricsController } from './metrics/metrics.controller.js';
import { JobQueue } from './queue/job-queue.js';
import { Worker } from './queue/worker.js';

@Controller('health')
class HealthController {
  constructor(@Inject(JobQueue) private readonly queue: JobQueue) {}

  @Get()
  async health() {
    return { status: 'ok', jobs: await this.queue.stats() };
  }
}

/** Migrates on start (if configured), wires the pipeline into the worker, starts and stops it. */
@Injectable()
class Lifecycle implements OnApplicationBootstrap, OnApplicationShutdown {
  constructor(
    @Inject(CONFIG) private readonly config: AppConfig,
    @Inject(Database) private readonly db: Database,
    @Inject(Worker) private readonly worker: Worker,
    @Inject(Extractor) private readonly extractor: Extractor,
    @Inject(InvoicesService) private readonly invoices: InvoicesService,
  ) {}

  async onApplicationBootstrap(): Promise<void> {
    if (this.config.MIGRATE_ON_START) await migrate(this.db);
    if (this.config.SEED_DEMO_DATA) await seed(this.db);
    registerPipeline(this.worker, {
      db: this.db,
      extractor: this.extractor,
      settings: this.invoices.settings,
    });
    if (this.config.WORKER_ENABLED) this.worker.start();
  }

  async onApplicationShutdown(): Promise<void> {
    await this.worker.stop();
    await this.db.close();
  }
}

@Module({})
export class AppModule {
  static register(config: AppConfig): DynamicModule {
    return {
      module: AppModule,
      imports: [
        MulterModule.register({
          limits: { fileSize: config.MAX_UPLOAD_MB * 1024 * 1024, files: 1 },
        }),
      ],
      controllers: [
        HealthController,
        InvoicesController,
        ExportsController,
        MasterDataController,
        MetricsController,
      ],
      providers: [
        { provide: CONFIG, useValue: config },
        { provide: Database, useFactory: () => Database.connect(config.DATABASE_URL) },
        { provide: JobQueue, useFactory: (db: Database) => new JobQueue(db), inject: [Database] },
        {
          provide: Worker,
          useFactory: (queue: JobQueue) =>
            new Worker(queue, {
              concurrency: config.WORKER_CONCURRENCY,
              pollMs: config.WORKER_POLL_MS,
            }),
          inject: [JobQueue],
        },
        {
          provide: Extractor,
          useFactory: () => new HttpExtractor(config.EXTRACTOR_URL, config.EXTRACTOR_TIMEOUT_MS),
        },
        InvoicesService,
        ExportsService,
        Lifecycle,
        { provide: APP_GUARD, useClass: ActorGuard },
        { provide: APP_FILTER, useClass: ProblemFilter },
      ],
    };
  }
}
