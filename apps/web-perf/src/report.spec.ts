import { existsSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { WORKSPACE_ROOT, type PerfConfig } from './config';
import { generateReports, readSamplesFromDirectory } from './generate';
import {
  buildReport,
  renderHtml,
  renderMarkdown,
  writeReports,
  type ReportMetadata,
} from './report';
import type { PerfSample } from './sample';
import { summarizeValues } from './stats';
import type { TelemetrySummary } from './telemetry';

const tempDirs: string[] = [];

afterEach(() => {
  vi.restoreAllMocks();
  while (tempDirs.length > 0) {
    rmSync(tempDirs.pop() ?? '', { recursive: true, force: true });
  }
});

function makeTempDir(): string {
  const directory = mkdtempSync(join(tmpdir(), 'mw-web-perf-report-'));
  tempDirs.push(directory);
  return directory;
}

function unavailableTelemetry(): TelemetrySummary {
  return {
    status: 'unavailable',
    reason: 'not-configured',
    source: null,
    totalSpans: 0,
    matchedSpans: 0,
    unmatchedSpans: 0,
    invalidSpans: 0,
    roles: [],
    cosmos: {
      calls: 0,
      totalRequestCharge: null,
      maxRequestCharge: null,
      throttled: 0,
      failures: 0,
      duration: summarizeValues([]),
    },
    coldStart: { observedSpans: 0, verifiedColdWorker: null, note: 'note' },
    deployment: { observedRevisions: [], runRevision: null, matchesRun: null },
  };
}

function sample(overrides: Partial<PerfSample> = {}): PerfSample {
  return {
    schemaVersion: 1,
    cohort: 'cold',
    journey: 'public-landing',
    repetition: 1,
    startedAt: '2026-12-29T10:00:00.000Z',
    baseOrigin: 'https://dev.example.test',
    auth: false,
    browserVersion: 'chromium-1',
    deploymentRevision: 'abcdef1234567',
    deploymentEnvironment: 'dev',
    metrics: {
      ttfbMs: 80,
      fcpMs: 900,
      lcpMs: 1400,
      cls: 0.02,
      shellVisibleMs: 700,
      contentReadyMs: 850,
      dataReadyMs: 900,
      loadEventMs: 1200,
      transferBytes: 150_000,
      cacheHits: 1,
      resourceCount: 10,
    },
    requests: [
      {
        method: 'GET',
        path: '/api/session',
        resourceType: 'fetch',
        status: 401,
        ok: false,
        durationMs: 120,
        waitMs: 100,
        receiveMs: 20,
        bytes: 120,
        cacheControl: 'no-store',
        fromServiceWorker: false,
        traceId: '0123456789abcdef0123456789abcdef',
      },
    ],
    remoteOrigins: ['https://cdn.example.test'],
    errors: ['http-401:/api/session'],
    traceIds: ['0123456789abcdef0123456789abcdef'],
    notes: [],
    ...overrides,
  };
}

function metadata(overrides: Partial<ReportMetadata> = {}): ReportMetadata {
  return {
    runId: 'baseline-1',
    baseOrigin: 'https://dev.example.test',
    authEnabled: false,
    authReason: 'PERF_AUTH_STORAGE_STATE was not configured.',
    deploymentRevision: 'abcdef1234567',
    deploymentEnvironment: 'dev',
    repetitions: 3,
    idleWaitMs: 60_000,
    idleRepetitions: 1,
    telemetry: unavailableTelemetry(),
    generatedAt: '2026-12-29T10:05:00.000Z',
    ...overrides,
  };
}

describe('summarizeValues', () => {
  it('reports nulls for unavailable metrics and stable percentiles', () => {
    expect(summarizeValues([null, undefined])).toEqual({
      count: 0,
      median: null,
      p95: null,
      min: null,
      max: null,
    });
    expect(summarizeValues([1, 2, 3, 4, 5])).toMatchObject({
      count: 5,
      median: 3,
      p95: 4.8,
      min: 1,
      max: 5,
    });
    expect(summarizeValues([42])).toMatchObject({ count: 1, median: 42, p95: 42 });
  });
});

describe('performance report builder', () => {
  it('summarizes cohorts, retains explicit unavailable fields and evaluates budgets', () => {
    const samples = [
      sample(),
      sample({
        cohort: 'warm',
        repetition: 2,
        metrics: { ...sample().metrics, fcpMs: 600, lcpMs: 1800, dataReadyMs: 1200 },
        requests: [
          {
            ...sample().requests[0],
            status: 200,
            ok: true,
            durationMs: 100,
          },
        ],
        errors: [],
      }),
      sample({
        cohort: 'idle-first',
        repetition: 1,
        metrics: { ...sample().metrics, lcpMs: 2600, fcpMs: 1800 },
      }),
      sample({
        journey: 'authenticated-dashboard',
        cohort: 'warm',
        repetition: 1,
        auth: true,
        metrics: { ...sample().metrics, dataReadyMs: 2400 },
        requests: [
          {
            ...sample().requests[0],
            path: '/api/households',
            status: 200,
            ok: true,
            durationMs: 700,
          },
        ],
        errors: [],
      }),
      sample({
        journey: 'authenticated-dashboard',
        cohort: 'cold',
        repetition: 1,
        auth: true,
        metrics: { ...sample().metrics, dataReadyMs: 3100 },
      }),
      sample({
        journey: 'authenticated-navigation',
        cohort: 'warm',
        repetition: 1,
        auth: true,
        metrics: { ...sample().metrics, dataReadyMs: 500 },
        requests: [],
        errors: [],
      }),
    ];

    const report = buildReport(metadata({ authEnabled: true, authReason: null }), samples);
    expect(report.summary.sampleCount).toBe(6);
    expect(report.summary.groups).toHaveLength(6);
    expect(report.availability.publicLanding.status).toBe('measured');
    expect(report.availability.authenticated.status).toBe('measured');
    const publicCold = report.summary.groups.find(
      (group) => group.journey === 'public-landing' && group.cohort === 'cold',
    );
    expect(publicCold?.metrics.fcpMs).toMatchObject({ median: 900, p95: 900, count: 1 });
    expect(publicCold?.smallSample).toBe(true);
    expect(publicCold?.apiRequestDuration.median).toBe(120);
    expect(report.budgets).toEqual(
      expect.arrayContaining([
        expect.objectContaining({ id: 'initial-visible-content', observedMs: 885, met: true }),
        expect.objectContaining({ id: 'landing-lcp', observedMs: 1780, met: true }),
        expect.objectContaining({ id: 'warm-api-p95', observedMs: 670, met: false }),
        expect.objectContaining({
          id: 'warm-dashboard-data-ready',
          observedMs: 2400,
          sampleCount: 1,
          met: false,
        }),
        expect.objectContaining({
          id: 'warm-navigation-data-ready',
          observedMs: 500,
          sampleCount: 1,
          met: true,
        }),
      ]),
    );
    expect(report.environment.browserVersions).toEqual(['chromium-1']);
    expect(report.telemetry.status).toBe('unavailable');
    expect(report.limitations.join(' ')).toContain('telemetry was unavailable');

    const markdown = renderMarkdown(report);
    expect(markdown).toContain('# MemoryWell deployed performance report');
    expect(markdown).toContain('| initial-visible-content |');
    expect(markdown).toContain('not met');
    expect(markdown).toContain('Backend/Cosmos telemetry was unavailable');
    const html = renderHtml(report);
    expect(html).toContain('<!doctype html>');
    expect(html).toContain('MemoryWell deployed performance report');
    expect(html).toContain('report.json');
  });

  it('marks missing metrics and unconfigured auth/telemetry explicitly', () => {
    const report = buildReport(
      metadata({ authEnabled: false, telemetry: unavailableTelemetry() }),
      [],
    );
    expect(report.availability.publicLanding).toEqual({
      status: 'unavailable',
      reason: 'No public landing samples were captured.',
    });
    expect(report.availability.authenticated.status).toBe('not-configured');
    expect(report.budgets.every((budget) => budget.met === null)).toBe(true);
    expect(report.budgets.every((budget) => budget.observedMs === null)).toBe(true);
    expect(report.summary.groups).toEqual([]);
    expect(report.limitations.join(' ')).toContain('Authenticated dashboard');
  });

  it('escapes dynamic values in HTML output', () => {
    const report = buildReport(
      metadata({
        baseOrigin: 'https://example.test"><script>alert(1)</script>',
        runId: '<img src=x onerror=alert(1)>',
      }),
      [sample({ errors: ['<script>x</script>'] })],
    );
    const html = renderHtml(report);
    expect(html).not.toContain('<script>alert(1)</script>');
    expect(html).not.toContain('<img src=x');
    expect(html).toContain('&lt;script&gt;');
  });
});

describe('report files and generation', () => {
  it('writes JSON, Markdown and HTML reports with sanitized samples', () => {
    const outputDir = makeTempDir();
    const report = buildReport(metadata(), [sample()]);
    const paths = writeReports(report, outputDir);
    expect(existsSync(paths.jsonPath)).toBe(true);
    expect(existsSync(paths.markdownPath)).toBe(true);
    expect(existsSync(paths.htmlPath)).toBe(true);
    const parsed = JSON.parse(readFileSync(paths.jsonPath, 'utf8')) as Record<string, unknown>;
    expect(parsed['schemaVersion']).toBe(1);
    expect(readFileSync(paths.markdownPath, 'utf8')).toContain('## Budgets');
    expect(readFileSync(paths.htmlPath, 'utf8')).toContain('<!doctype html>');
  });

  it('generates reports from sample files and counts invalid samples', () => {
    const outputDir = makeTempDir();
    const samplesDir = join(outputDir, 'samples');
    const config = {
      runId: 'run-1',
      baseOrigin: 'https://dev.example.test',
      authStorageState: null,
      deploymentRevision: 'abcdef1234567',
      deploymentEnvironment: 'dev',
      repetitions: 1,
      idleWaitMs: 0,
      idleRepetitions: 1,
      telemetryFile: null,
    } satisfies Parameters<typeof generateReports>[0]['config'];
    const samples = [{ ...sample(), baseOrigin: config.baseOrigin }];
    mkdirSync(samplesDir, { recursive: true });
    writeFileSync(join(samplesDir, 'one.json'), JSON.stringify(samples[0]));
    writeFileSync(join(samplesDir, 'bad.json'), '{broken');
    writeFileSync(join(samplesDir, 'not-sample.json'), JSON.stringify({ schemaVersion: 1 }));
    const parsed = readSamplesFromDirectory(samplesDir);
    expect(parsed.samples).toHaveLength(1);
    expect(parsed.invalidFiles).toBe(2);

    const result = generateReports({
      outputDir,
      config,
      generatedAt: '2026-12-29T10:00:00.000Z',
    });
    expect(result.report.summary.sampleCount).toBe(1);
    expect(result.report.run.invalidSampleFiles).toBe(2);
    expect(result.report.availability.authenticated.status).toBe('not-configured');
    expect(existsSync(result.paths.jsonPath)).toBe(true);
  });

  it('handles missing samples directory and telemetry file path', () => {
    const outputDir = makeTempDir();
    const config: Pick<
      PerfConfig,
      | 'runId'
      | 'baseOrigin'
      | 'authStorageState'
      | 'deploymentRevision'
      | 'deploymentEnvironment'
      | 'repetitions'
      | 'idleWaitMs'
      | 'idleRepetitions'
      | 'telemetryFile'
    > = {
      runId: 'run-2',
      baseOrigin: 'https://dev.example.test',
      authStorageState: '/tmp/outside-state.json',
      deploymentRevision: null,
      deploymentEnvironment: null,
      repetitions: 1,
      idleWaitMs: 0,
      idleRepetitions: 1,
      telemetryFile: join(WORKSPACE_ROOT, 'does-not-exist-telemetry.json'),
    };
    const result = generateReports({ outputDir, config });
    expect(result.report.summary.sampleCount).toBe(0);
    expect(result.report.availability.authenticated.status).toBe('unavailable');
    expect(result.report.telemetry.reason).toBe('file-not-found');
  });
});
