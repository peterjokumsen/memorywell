import type { Browser, BrowserContext, Page, Request, Response } from '@playwright/test';
import { mkdirSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import type { PerfConfig } from '../src/config.ts';
import type {
  PerfCohort,
  PerfJourney,
  PerfRequestRecord,
  PerfSample,
  PerfSampleMetrics,
} from '../src/sample.ts';
import { sanitizeCacheControl, sanitizeTraceparent, sanitizeUrl } from '../src/sanitize.ts';

let sampleCounter = 0;

export function writeSampleFile(outputDir: string, sample: PerfSample): string {
  const directory = join(outputDir, 'samples');
  mkdirSync(directory, { recursive: true });
  const file = join(directory, `sample-${Date.now()}-${process.pid}-${sampleCounter++}.json`);
  writeFileSync(file, `${JSON.stringify(sample)}\n`, 'utf8');
  return file;
}

export function delay(milliseconds: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, milliseconds));
}

interface Recorder {
  requests: PerfRequestRecord[];
  errors: string[];
  pending: Set<Promise<void>>;
  flush(): Promise<void>;
}

type BrowserMetrics = Pick<
  PerfSampleMetrics,
  'ttfbMs' | 'fcpMs' | 'lcpMs' | 'cls' | 'loadEventMs' | 'cacheHits' | 'resourceCount'
>;

type CollectedSampleMetrics = Pick<
  PerfSampleMetrics,
  'ttfbMs' | 'fcpMs' | 'lcpMs' | 'cls' | 'loadEventMs' | 'cacheHits' | 'resourceCount'
>;

function setupRecorder(page: Page, baseOrigin: string): Recorder {
  const requests: PerfRequestRecord[] = [];
  const errors: string[] = [];
  const pending = new Set<Promise<void>>();
  const records = new Map<Request, PerfRequestRecord>();

  const recordFor = (request: Request): PerfRequestRecord => {
    const existing = records.get(request);
    if (existing) return existing;
    const created: PerfRequestRecord = {
      method: request.method().toUpperCase(),
      path: sanitizeUrl(request.url(), baseOrigin),
      resourceType: request.resourceType(),
      status: null,
      ok: false,
      durationMs: null,
      waitMs: null,
      receiveMs: null,
      bytes: null,
      cacheControl: null,
      fromServiceWorker: false,
      traceId: null,
    };
    records.set(request, created);
    requests.push(created);
    return created;
  };

  page.on('request', (request) => {
    const record = recordFor(request);
    if (!['GET', 'HEAD', 'OPTIONS'].includes(record.method)) {
      errors.push(`non-read-only-request:${record.method}:${record.path}`);
    }
    const headers = request.headers();
    record.traceId = sanitizeTraceparent(headers['traceparent'] ?? headers['Traceparent']);
  });

  page.on('response', (response: Response) => {
    const request = response.request();
    const record = recordFor(request);
    const task = (async () => {
      try {
        await response.finished();
      } catch {
        /* response body completion is best-effort telemetry */
      }
      try {
        record.status = response.status();
        record.ok = response.ok();
        if (!record.ok) errors.push(`http-${record.status}:${record.path}`);
        record.fromServiceWorker = response.fromServiceWorker();
        record.cacheControl = sanitizeCacheControl(
          response.headers()['cache-control'] ?? response.headers()['Cache-Control'],
        );
        const allHeaders = await request.allHeaders();
        record.traceId = record.traceId ?? sanitizeTraceparent(allHeaders['traceparent']);
        const timing = request.timing();
        if (timing && Number.isFinite(timing.responseEnd)) {
          // Playwright timing fields other than startTime are relative to startTime.
          const duration = timing.responseEnd;
          const wait = timing.responseStart - timing.requestStart;
          const receive = timing.responseEnd - timing.responseStart;
          record.durationMs = duration >= 0 ? Math.round(duration * 10) / 10 : null;
          record.waitMs = wait >= 0 ? Math.round(wait * 10) / 10 : null;
          record.receiveMs = receive >= 0 ? Math.round(receive * 10) / 10 : null;
        }
        const sizes = await request.sizes();
        const body = sizes.responseBodySize >= 0 ? sizes.responseBodySize : 0;
        const headersSize = sizes.responseHeadersSize >= 0 ? sizes.responseHeadersSize : 0;
        record.bytes = body + headersSize > 0 ? body + headersSize : null;
      } catch {
        /* keep partial request telemetry */
      }
    })();
    pending.add(task);
    task.finally(() => pending.delete(task));
  });

  page.on('requestfailed', (request) => {
    const record = recordFor(request);
    errors.push(`requestfailed:${record.path}`);
  });
  page.on('console', (message) => {
    if (message.type() === 'error') errors.push('console-error');
  });
  page.on('pageerror', () => errors.push('pageerror'));

  return {
    requests,
    errors,
    pending,
    async flush() {
      for (let rounds = 0; rounds < 50 && pending.size > 0; rounds += 1) {
        await Promise.allSettled([...pending]);
      }
    },
  };
}

async function installPerfObservers(page: Page): Promise<void> {
  await page.addInitScript(() => {
    const state = { fcp: null as number | null, lcp: null as number | null, cls: 0 };
    (window as unknown as { __mwPerf: typeof state }).__mwPerf = state;
    try {
      new PerformanceObserver((list) => {
        for (const entry of list.getEntries()) {
          if (entry.entryType === 'largest-contentful-paint') {
            state.lcp = entry.startTime;
          }
        }
      }).observe({ type: 'largest-contentful-paint', buffered: true });
      new PerformanceObserver((list) => {
        for (const entry of list.getEntries()) {
          const shift = entry as PerformanceEntry & {
            hadRecentInput?: boolean;
            value?: number;
          };
          if (!shift.hadRecentInput && typeof shift.value === 'number') {
            state.cls += shift.value;
          }
        }
      }).observe({ type: 'layout-shift', buffered: true });
      new PerformanceObserver((list) => {
        for (const entry of list.getEntries()) {
          if (entry.name === 'first-contentful-paint' && state.fcp === null) {
            state.fcp = entry.startTime;
          }
        }
      }).observe({ type: 'paint', buffered: true });
    } catch {
      /* observers unavailable in this browser */
    }
  });
}

async function waitForPaintMetrics(page: Page): Promise<void> {
  await page.evaluate(
    () =>
      new Promise<void>((resolve) => {
        let settled = false;
        let observer: PerformanceObserver | null = null;
        const finish = () => {
          if (settled) return;
          settled = true;
          observer?.disconnect();
          requestAnimationFrame(() => requestAnimationFrame(() => resolve()));
        };
        const hasPaintMetrics = () =>
          performance.getEntriesByName('first-contentful-paint').length > 0 &&
          performance.getEntriesByType('largest-contentful-paint').length > 0;
        if (hasPaintMetrics()) {
          finish();
          return;
        }
        try {
          observer = new PerformanceObserver(() => {
            if (hasPaintMetrics()) finish();
          });
          observer.observe({ type: 'paint', buffered: true });
          observer.observe({ type: 'largest-contentful-paint', buffered: true });
        } catch {
          finish();
          return;
        }
        setTimeout(finish, 1_000);
      }),
  );
}

async function collectBrowserMetrics(page: Page): Promise<BrowserMetrics> {
  return page.evaluate(() => {
    const state =
      (
        window as unknown as {
          __mwPerf?: { fcp?: number | null; lcp?: number | null; cls?: number };
        }
      ).__mwPerf ?? {};
    const navigation = performance.getEntriesByType('navigation')[0] as
      PerformanceNavigationTiming | undefined;
    const resources = performance.getEntriesByType('resource') as PerformanceResourceTiming[];
    const fcpPaint = performance.getEntriesByName('first-contentful-paint')[0];
    const lcpEntries = performance.getEntriesByType('largest-contentful-paint');
    const lastLcp = lcpEntries.at(-1);
    return {
      ttfbMs:
        navigation && navigation.responseStart > 0
          ? Math.round(navigation.responseStart * 10) / 10
          : null,
      fcpMs:
        typeof state.fcp === 'number'
          ? Math.round(state.fcp * 10) / 10
          : fcpPaint
            ? Math.round(fcpPaint.startTime * 10) / 10
            : null,
      lcpMs:
        typeof state.lcp === 'number'
          ? Math.round(state.lcp * 10) / 10
          : lastLcp
            ? Math.round(lastLcp.startTime * 10) / 10
            : null,
      cls: typeof state.cls === 'number' ? Math.round(state.cls * 10000) / 10000 : null,
      loadEventMs:
        navigation && navigation.loadEventEnd > 0
          ? Math.round(navigation.loadEventEnd * 10) / 10
          : null,
      cacheHits: resources.filter(
        (entry) => entry.transferSize === 0 && entry.decodedBodySize > 0 && entry.duration > 0,
      ).length,
      resourceCount: resources.length,
    };
  });
}

function elapsed(since: number): number {
  return Math.round((performance.now() - since) * 10) / 10;
}

async function waitShell(page: Page, timeout: number): Promise<void> {
  await page.locator('.shell-header').waitFor({ state: 'visible', timeout });
}

async function waitLanding(page: Page, timeout: number): Promise<void> {
  await page.locator('#landing-title').waitFor({ state: 'visible', timeout });
}

async function waitDashboardContent(page: Page, timeout: number): Promise<void> {
  await page.locator('mw-dashboard mw-page-header').waitFor({ state: 'visible', timeout });
}

async function waitDashboardReady(page: Page, timeout: number): Promise<void> {
  await page.waitForFunction(
    () => {
      const dashboard = document.querySelector('mw-dashboard');
      if (!dashboard) return false;
      if (dashboard.querySelector('mw-loading-state')) return false;
      return Boolean(dashboard.querySelector('mw-chronicle-card, mw-empty-state, mw-error-state'));
    },
    undefined,
    { timeout },
  );
}

interface PageMeasurement {
  page: Page;
  recorder: Recorder;
  remoteOrigins: Set<string>;
  capture(): void;
}

async function preparePage(
  context: BrowserContext,
  config: PerfConfig,
): Promise<{ page: Page; attach: () => PageMeasurement }> {
  const page = await context.newPage();
  await installPerfObservers(page);
  return {
    page,
    attach: () => {
      const recorder = setupRecorder(page, config.baseOrigin);
      const remoteOrigins = new Set<string>();
      return {
        page,
        recorder,
        remoteOrigins,
        capture() {
          for (const entry of recorder.requests) {
            if (entry.path.startsWith('http://') || entry.path.startsWith('https://')) {
              try {
                const origin = new URL(entry.path).origin;
                if (origin !== config.baseOrigin) remoteOrigins.add(origin);
              } catch {
                /* ignore malformed sanitized URL */
              }
            }
          }
        },
      };
    },
  };
}

function toRequestList(recorder: Recorder): PerfRequestRecord[] {
  return recorder.requests.map((request) => ({ ...request }));
}

function uniqueStrings(values: string[]): string[] {
  return [...new Set(values)].sort();
}

async function buildSample(
  config: PerfConfig,
  browser: Browser,
  options: {
    cohort: PerfCohort;
    journey: PerfJourney;
    repetition: number;
    startedAt: string;
    metrics: CollectedSampleMetrics;
    shellVisibleMs: number | null;
    contentReadyMs: number | null;
    dataReadyMs: number | null;
    recorder: Recorder;
    remoteOrigins: Set<string>;
    notes?: string[];
  },
): Promise<PerfSample> {
  await options.recorder.flush();
  const traceIds = uniqueStrings(
    options.recorder.requests
      .map((request) => request.traceId)
      .filter((value): value is string => value !== null),
  );
  const byteValues = options.recorder.requests
    .map((request) => request.bytes)
    .filter((value): value is number => value !== null);
  const transferBytes = byteValues.length
    ? byteValues.reduce((sum, value) => sum + value, 0)
    : null;
  return {
    schemaVersion: 1,
    cohort: options.cohort,
    journey: options.journey,
    repetition: options.repetition,
    startedAt: options.startedAt,
    baseOrigin: config.baseOrigin,
    auth: config.authStorageState !== null,
    browserVersion: browser.version(),
    deploymentRevision: config.deploymentRevision,
    deploymentEnvironment: config.deploymentEnvironment,
    metrics: {
      ...options.metrics,
      shellVisibleMs: options.shellVisibleMs,
      contentReadyMs: options.contentReadyMs,
      dataReadyMs: options.dataReadyMs,
      transferBytes,
    },
    requests: toRequestList(options.recorder),
    remoteOrigins: [...options.remoteOrigins].sort(),
    errors: options.recorder.errors,
    traceIds,
    notes: options.notes ?? [],
  };
}

export async function createPerfContext(
  browser: Browser,
  config: PerfConfig,
): Promise<BrowserContext> {
  return browser.newContext({
    viewport: { width: 1280, height: 800 },
    storageState: config.authStorageState ?? undefined,
    acceptDownloads: false,
    serviceWorkers: 'allow',
  });
}

/** Warms a context's HTTP cache without recording a benchmark sample. */
export async function prewarmContext(
  context: BrowserContext,
  config: PerfConfig,
  journey: PerfJourney,
): Promise<void> {
  const page = await context.newPage();
  await installPerfObservers(page);
  if (journey === 'authenticated-navigation') {
    await page.goto(`${config.baseUrl}/dashboard`, {
      waitUntil: 'domcontentloaded',
      timeout: config.navigationTimeoutMs,
    });
    await waitDashboardReady(page, config.navigationTimeoutMs);
  } else {
    const path = journey === 'public-landing' ? '/' : '/dashboard';
    await page.goto(`${config.baseUrl}${path}`, {
      waitUntil: 'domcontentloaded',
      timeout: config.navigationTimeoutMs,
    });
    if (journey === 'public-landing') {
      await waitLanding(page, config.navigationTimeoutMs);
    } else {
      await waitDashboardReady(page, config.navigationTimeoutMs);
    }
  }
  await page.close();
}

export async function measureDocumentJourney(
  context: BrowserContext,
  browser: Browser,
  config: PerfConfig,
  options: {
    journey: 'public-landing' | 'authenticated-dashboard';
    cohort: PerfCohort;
    repetition: number;
    notes?: string[];
  },
): Promise<PerfSample> {
  const { page, attach } = await preparePage(context, config);
  const measurement = attach();
  const target = options.journey === 'public-landing' ? '/' : '/dashboard';
  const startedAt = new Date().toISOString();
  const navigationStart = performance.now();
  try {
    await page.goto(`${config.baseUrl}${target}`, {
      waitUntil: 'domcontentloaded',
      timeout: config.navigationTimeoutMs,
    });
    await waitShell(page, config.navigationTimeoutMs);
    const shellVisibleMs = elapsed(navigationStart);
    let contentReadyMs: number;
    let dataReadyMs: number;
    if (options.journey === 'public-landing') {
      await waitLanding(page, config.navigationTimeoutMs);
      contentReadyMs = elapsed(navigationStart);
      dataReadyMs = contentReadyMs;
    } else {
      await waitDashboardContent(page, config.navigationTimeoutMs);
      contentReadyMs = elapsed(navigationStart);
      await waitDashboardReady(page, config.navigationTimeoutMs);
      dataReadyMs = elapsed(navigationStart);
    }
    await waitForPaintMetrics(page);
    const metrics = await collectBrowserMetrics(page);
    measurement.capture();
    return await buildSample(config, browser, {
      cohort: options.cohort,
      journey: options.journey,
      repetition: options.repetition,
      startedAt,
      metrics,
      shellVisibleMs,
      contentReadyMs,
      dataReadyMs,
      recorder: measurement.recorder,
      remoteOrigins: measurement.remoteOrigins,
      notes: options.notes,
    });
  } finally {
    await page.close();
  }
}

export async function measureSpaNavigation(
  context: BrowserContext,
  browser: Browser,
  config: PerfConfig,
  options: { cohort: PerfCohort; repetition: number; notes?: string[] },
): Promise<PerfSample> {
  const { page, attach } = await preparePage(context, config);
  try {
    await page.goto(`${config.baseUrl}/`, {
      waitUntil: 'domcontentloaded',
      timeout: config.navigationTimeoutMs,
    });
    await waitShell(page, config.navigationTimeoutMs);
    const navLink = page
      .getByRole('navigation', { name: 'Main navigation' })
      .getByRole('link', { name: 'Dashboard' });
    await navLink.waitFor({ state: 'visible', timeout: config.actionTimeoutMs });
    const measurement = attach();
    const startedAt = new Date().toISOString();
    const clickStart = performance.now();
    await navLink.click();
    await waitDashboardContent(page, config.navigationTimeoutMs);
    const contentReadyMs = elapsed(clickStart);
    await waitDashboardReady(page, config.navigationTimeoutMs);
    const dataReadyMs = elapsed(clickStart);
    await waitForPaintMetrics(page);
    const metrics = await collectBrowserMetrics(page);
    measurement.capture();
    const notes = [
      ...(options.notes ?? []),
      'SPA navigation from public landing after shell load; document TTFB is not applicable.',
    ];
    return await buildSample(config, browser, {
      cohort: options.cohort,
      journey: 'authenticated-navigation',
      repetition: options.repetition,
      startedAt,
      metrics: {
        ...metrics,
        ttfbMs: null,
        loadEventMs: null,
      },
      shellVisibleMs: null,
      contentReadyMs,
      dataReadyMs,
      recorder: measurement.recorder,
      remoteOrigins: measurement.remoteOrigins,
      notes,
    });
  } finally {
    await page.close();
  }
}
