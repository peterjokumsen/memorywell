import { mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { afterEach, describe, expect, it } from 'vitest';
import { loadTelemetrySummary, summarizeTelemetry } from './telemetry';

const traceId = '0123456789abcdef0123456789abcdef';
const otherTrace = 'abcdef0123456789abcdef0123456789';
const revision = 'abcdef1234567';
const tempDirs: string[] = [];

afterEach(() => {
  while (tempDirs.length > 0) {
    rmSync(tempDirs.pop() ?? '', { recursive: true, force: true });
  }
});

describe('telemetry summary', () => {
  it('correlates matched spans, Cosmos RUs, throttling, failures and cold starts', () => {
    const summary = summarizeTelemetry(
      {
        source: 'application-insights',
        deploymentRevision: revision,
        spans: [
          {
            traceId,
            role: 'memorywell-bff',
            name: 'GET /api/session',
            durationMs: 120,
            success: true,
            statusCode: '200',
            coldStart: true,
          },
          {
            traceId,
            role: 'memorywell-bff',
            name: 'Cosmos read',
            type: 'Azure Cosmos DB',
            durationMs: 40,
            success: false,
            statusCode: 429,
            requestCharge: 7.5,
            throttled: true,
            token: 'secret-token-must-be-ignored',
          },
          {
            traceId,
            role: 'memorywell-bff',
            name: 'Cosmos query',
            dependencyType: 'cosmosdb',
            durationMs: 60,
            success: true,
            ru: 2.5,
          },
          {
            traceId: otherTrace,
            role: 'memorywell-workers',
            durationMs: 999,
            success: false,
          },
          'invalid span',
        ],
      },
      { traceIds: new Set([traceId]), runRevision: revision },
    );

    expect(summary.status).toBe('provided');
    expect(summary.source).toBe('application-insights');
    expect(summary.totalSpans).toBe(4);
    expect(summary.matchedSpans).toBe(3);
    expect(summary.unmatchedSpans).toBe(1);
    expect(summary.invalidSpans).toBe(1);
    expect(summary.roles).toEqual([
      {
        role: 'memorywell-bff',
        count: 3,
        failures: 1,
        duration: { count: 3, median: 60, p95: 114, min: 40, max: 120 },
      },
    ]);
    expect(summary.cosmos).toMatchObject({
      calls: 2,
      totalRequestCharge: 10,
      maxRequestCharge: 7.5,
      throttled: 1,
      failures: 1,
    });
    expect(summary.cosmos.duration).toMatchObject({ count: 2, min: 40, max: 60 });
    expect(summary.coldStart.verifiedColdWorker).toBe(true);
    expect(summary.deployment).toEqual({
      observedRevisions: [revision],
      runRevision: revision,
      matchesRun: true,
    });
    expect(JSON.stringify(summary)).not.toContain('secret-token');
  });

  it('reports no correlated spans and unavailable cold-start verification explicitly', () => {
    const summary = summarizeTelemetry(
      [{ traceId: otherTrace, role: 'memorywell-bff', durationMs: 10 }],
      { traceIds: new Set([traceId]), runRevision: revision },
    );
    expect(summary.matchedSpans).toBe(0);
    expect(summary.reason).toBe('no-correlated-spans');
    expect(summary.coldStart.verifiedColdWorker).toBeNull();
    expect(summary.deployment.matchesRun).toBeNull();
    expect(summary.cosmos.totalRequestCharge).toBeNull();
  });

  it('handles unavailable or malformed telemetry files without failing the report', () => {
    expect(loadTelemetrySummary(null, { traceIds: new Set(), runRevision: null }).status).toBe(
      'unavailable',
    );
    expect(
      loadTelemetrySummary('/tmp/missing-mw-perf-telemetry.json', {
        traceIds: new Set(),
        runRevision: null,
      }),
    ).toMatchObject({ status: 'unavailable', reason: 'file-not-found' });

    const directory = mkdtempSync(join(tmpdir(), 'mw-web-perf-telemetry-'));
    tempDirs.push(directory);
    const path = join(directory, 'telemetry.json');
    writeFileSync(path, '{not-json', 'utf8');
    expect(loadTelemetrySummary(path, { traceIds: new Set(), runRevision: null })).toMatchObject({
      status: 'unavailable',
      reason: 'unreadable-export',
    });

    writeFileSync(path, JSON.stringify([]), 'utf8');
    expect(loadTelemetrySummary(path, { traceIds: new Set(), runRevision: null })).toMatchObject({
      status: 'provided',
      reason: 'no-correlated-spans',
    });
  });
});
