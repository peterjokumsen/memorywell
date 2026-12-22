import { describe, expect, it } from 'vitest';
import { summarizeEntries, type ScreenshotManifest } from './manifest';
import {
  completenessLabel,
  displayRunValue,
  resolveReportOverview,
  safeRunUrl,
} from './report-provenance';

const entry = {
  platform: 'web' as const,
  app: 'web-dashboard',
  device: 'desktop-chrome',
  state: 'populated',
  status: 'unchanged' as const,
  images: { current: 'images/current/web-dashboard/desktop-chrome/populated.png' },
};

function manifest(overrides: Partial<ScreenshotManifest> = {}): ScreenshotManifest {
  const entries = overrides.entries ?? [entry];
  return {
    schemaVersion: 1,
    generatedAt: '2026-12-21T12:00:00Z',
    baseline: { label: 'nightly baseline' },
    summary: summarizeEntries(entries),
    entries,
    ...overrides,
  };
}

describe('report provenance overview', () => {
  it('exposes complete current/baseline provenance and compared status', () => {
    const overview = resolveReportOverview(
      manifest({
        current: {
          runId: 123,
          runUrl: 'https://github.com/peterjokumsen/memorywell/actions/runs/123',
          commit: 'abc1234',
          branch: 'main',
          pullRequest: 42,
          capturedAt: '2026-12-21T11:00:00Z',
          status: 'succeeded',
          scope: 'full',
        },
        baseline: {
          label: 'nightly run #100',
          run: { runId: '100', commit: 'def5678', branch: 'main' },
        },
        capture: { status: 'succeeded', scope: 'full', complete: true },
        comparison: { status: 'compared', complete: true },
      }),
    );

    expect(overview.captureStatusLabel).toBe('Succeeded');
    expect(overview.captureScopeLabel).toBe('Full capture');
    expect(overview.captureCompleteLabel).toBe('Complete');
    expect(overview.comparisonStatusLabel).toBe('Compared');
    expect(overview.comparisonCompleteLabel).toBe('Complete');
    expect(overview.currentRun?.commit).toBe('abc1234');
    expect(overview.baselineRun?.runId).toBe('100');
    expect(overview.notices).toEqual([]);
  });

  it('distinguishes unknown metadata, failed capture, first-run and affected-only scope', () => {
    const legacy = resolveReportOverview(manifest({ baseline: undefined }));
    expect(legacy.captureStatusLabel).toBe('Unknown');
    expect(legacy.captureCompleteLabel).toBe('Unknown');
    expect(legacy.comparisonStatusLabel).toBe('Awaiting baseline');
    expect(legacy.notices.map((notice) => notice.title)).toContain('Awaiting baseline');

    const failed = resolveReportOverview(
      manifest({
        entries: [],
        capture: { status: 'failed', scope: 'affected', complete: false },
        comparison: { status: 'failed', complete: false },
      }),
    );
    expect(failed.captureStatusLabel).toBe('Failed');
    expect(failed.captureScopeLabel).toBe('Affected apps only (PR scope)');
    expect(failed.captureCompleteLabel).toBe('Incomplete');
    expect(failed.comparisonStatusLabel).toBe('Failed');
    expect(failed.notices.map((notice) => notice.title)).toEqual([
      'Incomplete capture',
      'Comparison failed',
      'Incomplete comparison',
      'Affected apps only',
      'Capture failed',
    ]);

    const unavailable = resolveReportOverview(
      manifest({
        baseline: { label: 'none (no baseline found)' },
        capture: { status: 'succeeded', scope: 'full', complete: false },
        comparison: { status: 'unavailable', complete: false },
      }),
    );
    expect(unavailable.comparisonStatusLabel).toBe('Unavailable');
    expect(unavailable.notices.map((notice) => notice.title)).toContain('Comparison unavailable');
    expect(unavailable.notices.map((notice) => notice.title)).toContain('Incomplete capture');
  });

  it('labels partial capture and zero entries distinctly', () => {
    const partial = resolveReportOverview(
      manifest({
        capture: { status: 'partial', complete: false },
        comparison: { status: 'compared' },
      }),
    );
    expect(partial.notices.map((notice) => notice.title)).toContain('Incomplete capture');

    const empty = resolveReportOverview(manifest({ entries: [], capture: { status: 'not-run' } }));
    expect(
      empty.notices.find((notice) => notice.title === 'No screenshot entries')?.body,
    ).toContain('Capture was not run');
    expect(completenessLabel(undefined)).toBe('Unknown');
    expect(completenessLabel(false)).toBe('Incomplete');
  });

  it('only exposes safe http(s) links and marks missing identifiers unknown', () => {
    expect(safeRunUrl('https://github.com/org/repo/actions/runs/1')).toBe(
      'https://github.com/org/repo/actions/runs/1',
    );
    expect(safeRunUrl('javascript:alert(1)')).toBeNull();
    expect(safeRunUrl('not a url')).toBeNull();
    expect(displayRunValue(undefined)).toBe('Unknown');
    expect(displayRunValue(123)).toBe('123');
  });
});
