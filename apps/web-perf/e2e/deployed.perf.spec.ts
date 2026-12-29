import { expect, test, type Browser } from '@playwright/test';
import { loadPerfConfig } from '../src/config.ts';
import type { PerfJourney } from '../src/sample.ts';
import {
  createPerfContext,
  delay,
  measureDocumentJourney,
  measureSpaNavigation,
  prewarmContext,
  writeSampleFile,
} from './measure.ts';

const config = loadPerfConfig(process.env);
const PUBLIC_JOURNEY: PerfJourney = 'public-landing';
const DASHBOARD_JOURNEY: PerfJourney = 'authenticated-dashboard';
const NAVIGATION_JOURNEY: PerfJourney = 'authenticated-navigation';

test.describe.configure({ mode: 'serial' });

async function runCold(
  browser: Browser,
  journey: PerfJourney,
  notes: string[] = [],
): Promise<void> {
  for (let repetition = 1; repetition <= config.repetitions; repetition += 1) {
    const context = await createPerfContext(browser, config);
    try {
      const sample =
        journey === NAVIGATION_JOURNEY
          ? await measureSpaNavigation(context, browser, config, {
              cohort: 'cold',
              repetition,
              notes,
            })
          : await measureDocumentJourney(context, browser, config, {
              journey: journey === PUBLIC_JOURNEY ? 'public-landing' : 'authenticated-dashboard',
              cohort: 'cold',
              repetition,
              notes,
            });
      expect(sample.requests.length).toBeGreaterThan(0);
      expect(sample.errors.filter((error) => error.startsWith('non-read-only-request'))).toEqual(
        [],
      );
      writeSampleFile(config.outputDir, sample);
    } finally {
      await context.close();
    }
  }
}

async function runWarm(browser: Browser, journey: PerfJourney): Promise<void> {
  const context = await createPerfContext(browser, config);
  try {
    await prewarmContext(context, config, journey);
    for (let repetition = 1; repetition <= config.repetitions; repetition += 1) {
      const sample =
        journey === NAVIGATION_JOURNEY
          ? await measureSpaNavigation(context, browser, config, {
              cohort: 'warm',
              repetition,
            })
          : await measureDocumentJourney(context, browser, config, {
              journey: journey === PUBLIC_JOURNEY ? 'public-landing' : 'authenticated-dashboard',
              cohort: 'warm',
              repetition,
            });
      expect(sample.requests.length).toBeGreaterThan(0);
      expect(sample.errors.filter((error) => error.startsWith('non-read-only-request'))).toEqual(
        [],
      );
      writeSampleFile(config.outputDir, sample);
    }
  } finally {
    await context.close();
  }
}

async function runIdleFirst(browser: Browser, journey: PerfJourney): Promise<void> {
  for (let repetition = 1; repetition <= config.idleRepetitions; repetition += 1) {
    await delay(config.idleWaitMs);
    const context = await createPerfContext(browser, config);
    try {
      const notes = [
        `Waited ${config.idleWaitMs} ms with no requests before the first navigation; cold worker status requires telemetry.`,
      ];
      const sample = await measureDocumentJourney(context, browser, config, {
        journey: journey === PUBLIC_JOURNEY ? 'public-landing' : 'authenticated-dashboard',
        cohort: 'idle-first',
        repetition,
        notes,
      });
      expect(sample.requests.length).toBeGreaterThan(0);
      expect(sample.errors.filter((error) => error.startsWith('non-read-only-request'))).toEqual(
        [],
      );
      writeSampleFile(config.outputDir, sample);
    } finally {
      await context.close();
    }
  }
}

test.describe('public landing performance', () => {
  test('cold browser cache cohort', async ({ browser }) => {
    await runCold(browser, PUBLIC_JOURNEY);
  });

  test('warm browser cache cohort', async ({ browser }) => {
    await runWarm(browser, PUBLIC_JOURNEY);
  });

  test('idle-first request cohort', async ({ browser }) => {
    await runIdleFirst(browser, PUBLIC_JOURNEY);
  });
});

if (config.authStorageState !== null) {
  test.describe('authenticated dashboard performance', () => {
    test('dashboard cold browser cache cohort', async ({ browser }) => {
      await runCold(browser, DASHBOARD_JOURNEY);
    });

    test('dashboard warm browser cache cohort', async ({ browser }) => {
      await runWarm(browser, DASHBOARD_JOURNEY);
    });

    test('dashboard idle-first request cohort', async ({ browser }) => {
      await runIdleFirst(browser, DASHBOARD_JOURNEY);
    });

    test('representative navigation cold cohort', async ({ browser }) => {
      await runCold(browser, NAVIGATION_JOURNEY);
    });

    test('representative navigation warm cohort', async ({ browser }) => {
      await runWarm(browser, NAVIGATION_JOURNEY);
    });
  });
}
