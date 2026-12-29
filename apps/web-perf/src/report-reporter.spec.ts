import { existsSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { afterEach, describe, expect, it, vi } from 'vitest';
import PerfReportReporter from './report-reporter';
import { isPerfSample, type PerfSample } from './sample';

const tempDirs: string[] = [];
const originalEnv = { ...process.env };

afterEach(() => {
  vi.restoreAllMocks();
  process.env = { ...originalEnv };
  while (tempDirs.length > 0) {
    rmSync(tempDirs.pop() ?? '', { recursive: true, force: true });
  }
});

function makeOutputDir(): string {
  const directory = mkdtempSync(join(tmpdir(), 'mw-web-perf-reporter-'));
  tempDirs.push(directory);
  return directory;
}

const sample: PerfSample = {
  schemaVersion: 1,
  cohort: 'cold',
  journey: 'public-landing',
  repetition: 1,
  startedAt: '2026-12-29T10:00:00.000Z',
  baseOrigin: 'https://dev.example.test',
  auth: false,
  browserVersion: 'chromium-1',
  deploymentRevision: null,
  deploymentEnvironment: null,
  metrics: {
    ttfbMs: 100,
    fcpMs: 800,
    lcpMs: 1200,
    cls: 0,
    shellVisibleMs: 500,
    contentReadyMs: 700,
    dataReadyMs: 700,
    loadEventMs: 1000,
    transferBytes: 1000,
    cacheHits: 0,
    resourceCount: 3,
  },
  requests: [],
  remoteOrigins: [],
  errors: [],
  traceIds: [],
  notes: [],
};

describe('PerfReportReporter', () => {
  it('clears samples on begin and writes all reports on end', () => {
    const outputDir = makeOutputDir();
    process.env['PERF_BASE_URL'] = 'https://dev.example.test';
    process.env['PERF_RUN_ID'] = 'reporter-run';
    process.env['PERF_OUTPUT_DIR'] = outputDir;
    delete process.env['PERF_AUTH_STORAGE_STATE'];
    delete process.env['PERF_TELEMETRY_FILE'];
    const log = vi.spyOn(console, 'log').mockImplementation(() => undefined);
    const reporter = new PerfReportReporter({ outputDir });

    reporter.onBegin({} as never, {} as never);
    mkdirSync(join(outputDir, 'samples'), { recursive: true });
    writeFileSync(join(outputDir, 'samples', 'sample.json'), JSON.stringify(sample));
    reporter.onEnd({ status: 'passed' } as never);

    expect(existsSync(join(outputDir, 'report.json'))).toBe(true);
    expect(existsSync(join(outputDir, 'summary.md'))).toBe(true);
    expect(existsSync(join(outputDir, 'index.html'))).toBe(true);
    expect(log).toHaveBeenCalledWith(expect.stringContaining('Performance report (passed)'));
  });

  it('validates sample shape for report ingestion', () => {
    expect(isPerfSample(sample)).toBe(true);
    expect(isPerfSample(null)).toBe(false);
    expect(isPerfSample({ ...sample, schemaVersion: 2 })).toBe(false);
    expect(isPerfSample({ ...sample, cohort: 'unknown' })).toBe(false);
    expect(isPerfSample({ ...sample, journey: 'unknown' })).toBe(false);
    expect(isPerfSample({ ...sample, metrics: null })).toBe(false);
    expect(isPerfSample({ ...sample, requests: 'none' })).toBe(false);
    expect(isPerfSample({ ...sample, baseOrigin: 1 })).toBe(false);
  });
});
