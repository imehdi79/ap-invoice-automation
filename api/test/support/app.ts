import type { INestApplication } from '@nestjs/common';
import { Test } from '@nestjs/testing';
import request from 'supertest';
import { AppModule } from '../../src/app.module.js';
import { loadConfig } from '../../src/config.js';
import { Database } from '../../src/db/database.js';
import { Extractor } from '../../src/extractor/extractor.js';
import { Worker } from '../../src/queue/worker.js';
import { createTestDatabase } from './db.js';
import { FakeExtractor } from './fake-extractor.js';

export interface TestApp {
  app: INestApplication;
  http: ReturnType<typeof request>;
  worker: Worker;
  db: Database;
  extractor: FakeExtractor;
  /** Run every queued job (extract, match) to completion. */
  drain: () => Promise<number>;
  close: () => Promise<void>;
}

/** The real app on a fresh database, with the extractor faked and the worker driven by hand. */
export async function startApp(): Promise<TestApp> {
  const database = await createTestDatabase();
  const extractor = new FakeExtractor();
  const config = loadConfig({
    DATABASE_URL: database.url,
    WORKER_ENABLED: 'false',
    MIGRATE_ON_START: 'false',
    DATEV_CONSULTANT_NUMBER: '29098',
    DATEV_CLIENT_NUMBER: '55003',
  });
  const moduleRef = await Test.createTestingModule({ imports: [AppModule.register(config)] })
    .overrideProvider(Extractor)
    .useValue(extractor)
    .compile();
  const app = moduleRef.createNestApplication({ logger: false });
  await app.init();
  const worker = app.get(Worker);
  return {
    app,
    http: request(app.getHttpServer()),
    worker,
    db: app.get(Database),
    extractor,
    drain: () => worker.drain(),
    close: async () => {
      await app.close();
      await database.drop();
    },
  };
}
