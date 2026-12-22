import { describe, expect, it } from 'vitest';
import {
  summarizeEntries,
  validateManifest,
  type ScreenshotManifest,
  type ScreenshotManifestEntry,
} from './manifest';

function makeEntry(overrides: Partial<ScreenshotManifestEntry> = {}): ScreenshotManifestEntry {
  return {
    platform: 'web',
    app: 'web-dashboard',
    device: 'desktop-chrome',
    state: 'populated',
    status: 'changed',
    images: {
      current: 'images/current/web-dashboard/desktop-chrome/populated.png',
      previous: 'images/previous/web-dashboard/desktop-chrome/populated.png',
      diff: 'images/diff/web-dashboard/desktop-chrome/populated.png',
    },
    diffPixels: 12,
    comparisonPixels: 400,
    ...overrides,
  };
}

function makeManifest(entries: ScreenshotManifestEntry[]): ScreenshotManifest {
  return {
    schemaVersion: 1,
    generatedAt: '2026-12-21T12:00:00Z',
    baseline: { label: 'nightly' },
    summary: summarizeEntries(entries),
    entries,
  };
}

describe('validateManifest', () => {
  it('accepts web and mobile entries and computes summary', () => {
    const entries = [
      makeEntry(),
      makeEntry({
        platform: 'mobile',
        app: 'mobile-app',
        device: 'iphone-15',
        state: 'ready',
        status: 'unchanged',
        images: { current: 'images/current/mobile-app/iphone-15/ready.png' },
        diffPixels: undefined,
        comparisonPixels: undefined,
      }),
    ];
    const result = validateManifest(makeManifest(entries));

    expect(result.valid).toBe(true);
    expect(result.errors).toEqual([]);
    expect(result.manifest?.entries).toHaveLength(2);
    expect(result.summary).toEqual({
      changed: 1,
      new: 0,
      removed: 0,
      unchanged: 1,
      total: 2,
    });
  });

  it('reports contract violations', () => {
    const tests: Array<{ name: string; value: unknown; error: string }> = [
      { name: 'non-object', value: null, error: 'manifest must be a JSON object' },
      {
        name: 'schema version',
        value: { ...makeManifest([makeEntry()]), schemaVersion: 2 },
        error: 'schemaVersion must be 1',
      },
      {
        name: 'generatedAt',
        value: { ...makeManifest([makeEntry()]), generatedAt: 'not-a-date' },
        error: 'generatedAt must be an ISO timestamp',
      },
      {
        name: 'platform',
        value: makeManifest([makeEntry({ platform: 'desktop' as never })]),
        error: 'platform must be web or mobile',
      },
      {
        name: 'status',
        value: {
          ...makeManifest([makeEntry()]),
          entries: [{ ...makeEntry(), status: 'unknown' }],
        },
        error: 'status must be changed, new, removed, or unchanged',
      },
      {
        name: 'unsafe path',
        value: makeManifest([
          makeEntry({ images: { ...makeEntry().images, current: '../secret.png' } }),
        ]),
        error: 'must be a relative path inside the report',
      },
      {
        name: 'missing diff',
        value: makeManifest([makeEntry({ images: { ...makeEntry().images, diff: undefined } })]),
        error: 'images.diff is required for changed entries',
      },
      {
        name: 'new missing current',
        value: makeManifest([
          makeEntry({
            status: 'new',
            images: {},
            diffPixels: undefined,
            comparisonPixels: undefined,
          }),
        ]),
        error: 'images.current is required for new entries',
      },
      {
        name: 'removed missing previous',
        value: makeManifest([
          makeEntry({
            status: 'removed',
            images: {},
            diffPixels: undefined,
            comparisonPixels: undefined,
          }),
        ]),
        error: 'images.previous is required for removed entries',
      },
      {
        name: 'summary mismatch',
        value: {
          ...makeManifest([makeEntry()]),
          summary: { changed: 2, new: 0, removed: 0, unchanged: 0, total: 2 },
        },
        error: 'summary counts do not match entries',
      },
      {
        name: 'duplicate entries',
        value: makeManifest([makeEntry(), makeEntry()]),
        error: 'duplicates',
      },
      {
        name: 'changed pixels',
        value: makeManifest([makeEntry({ diffPixels: 0 })]),
        error: 'diffPixels must be greater than 0',
      },
      {
        name: 'missing baseline label',
        value: { ...makeManifest([makeEntry()]), baseline: {} },
        error: 'baseline.label must be a non-empty string',
      },
    ];

    for (const test of tests) {
      const result = validateManifest(test.value);
      expect(result.valid, test.name).toBe(false);
      expect(result.manifest, test.name).toBeNull();
      expect(result.errors.join(' '), test.name).toContain(test.error);
    }
  });

  it('accepts optional provenance metadata and rejects invalid metadata', () => {
    const withMetadata = {
      ...makeManifest([makeEntry()]),
      baseline: {
        label: 'nightly run #10',
        run: {
          runId: 10,
          runUrl: 'https://github.com/org/repo/actions/runs/10',
          commit: 'abc1234',
          branch: 'main',
          pullRequest: 12,
          capturedAt: '2026-12-21T03:00:00Z',
          status: 'succeeded',
          scope: 'full',
        },
      },
      current: {
        runId: '11',
        runUrl: 'https://github.com/org/repo/actions/runs/11',
        commit: 'def5678',
        branch: 'feat/x',
        status: 'succeeded',
        scope: 'affected',
      },
      capture: { status: 'partial', scope: 'affected', complete: false, apps: ['web-dashboard'] },
      comparison: { status: 'compared', complete: true },
    };
    const valid = validateManifest(withMetadata);
    expect(valid.valid).toBe(true);
    expect(valid.manifest?.current?.pullRequest).toBeUndefined();
    expect(valid.manifest?.baseline?.run?.runId).toBe(10);
    expect(valid.manifest?.capture?.scope).toBe('affected');
    expect(valid.manifest?.comparison?.status).toBe('compared');

    const invalidCases: unknown[] = [
      { ...withMetadata, current: { runUrl: 'javascript:alert(1)' } },
      { ...withMetadata, current: { runId: -1 } },
      { ...withMetadata, current: { pullRequest: 0 } },
      { ...withMetadata, baseline: { label: 'nightly', run: { capturedAt: 'yesterday' } } },
      { ...withMetadata, capture: { status: 'unknown-status' } },
      { ...withMetadata, capture: { complete: 'yes' } },
      { ...withMetadata, comparison: { status: 'maybe' } },
    ];
    for (const value of invalidCases) {
      const result = validateManifest(value);
      expect(result.valid).toBe(false);
      expect(result.errors.length).toBeGreaterThan(0);
    }
  });

  it('validates first-run, partial/failed captures and unavailable baseline provenance fixtures', () => {
    const shared = {
      ...makeManifest([makeEntry()]),
      current: {
        runId: 101,
        runUrl: 'https://github.com/org/repo/actions/runs/101',
        commit: 'head456',
        branch: 'feat/x',
        pullRequest: 42,
        capturedAt: '2026-12-22T03:00:00Z',
        status: 'succeeded',
        scope: 'affected',
      },
      capture: { status: 'partial', scope: 'affected', complete: false, apps: ['web-dashboard'] },
      comparison: { status: 'compared', complete: true },
    };
    const valid = validateManifest({
      ...shared,
      baseline: {
        label: 'nightly-web-screenshots.yml run #100',
        run: {
          runId: 100,
          runUrl: 'https://github.com/org/repo/actions/runs/100',
          commit: 'base123',
          branch: 'main',
          capturedAt: '2026-12-21T03:00:00Z',
          status: 'succeeded',
          scope: 'full',
        },
      },
    });
    expect(valid.valid).toBe(true);
    expect(valid.manifest?.current?.pullRequest).toBe(42);
    expect(valid.manifest?.baseline?.run?.commit).toBe('base123');

    const firstRun = validateManifest({
      ...makeManifest([]),
      baseline: { label: 'none (first run - no baseline yet)' },
      current: shared.current,
      capture: { status: 'succeeded', scope: 'full', complete: true },
      comparison: { status: 'awaiting-baseline', complete: false },
    });
    expect(firstRun.valid).toBe(true);

    const failed = validateManifest({
      ...makeManifest([]),
      baseline: { label: 'unavailable (baseline artifact missing or expired)' },
      current: { ...shared.current, status: 'failed' },
      capture: { status: 'failed', scope: 'full', complete: false },
      comparison: { status: 'unavailable', complete: false },
    });
    expect(failed.valid).toBe(true);
    expect(failed.summary.total).toBe(0);
  });

  it('validates optional expected coverage metadata separately from entries and summary', () => {
    const scenarios = [
      {
        platform: 'web' as const,
        app: 'web-shell',
        device: 'pixel-7',
        state: 'mobile-overflow-open',
        theme: 'dark' as const,
      },
      {
        platform: 'web' as const,
        app: 'web-shell',
        device: 'desktop-chrome',
        state: 'mobile-overflow-open',
        theme: 'dark' as const,
        outcome: 'not-applicable' as const,
      },
    ];
    const valid = validateManifest({
      ...makeManifest([makeEntry()]),
      expected: scenarios,
    });
    expect(valid.valid).toBe(true);
    expect(valid.manifest?.expected).toEqual(scenarios);
    expect(valid.summary.total).toBe(1);
    expect(valid.manifest?.entries).toHaveLength(1);

    for (const invalid of [
      [{ ...scenarios[0], platform: 'desktop' }],
      [{ ...scenarios[0], state: '' }],
      [{ ...scenarios[0], theme: 'sepia' }],
      [{ ...scenarios[0], outcome: 'ignored' }],
      [scenarios[0], scenarios[0]],
    ]) {
      const result = validateManifest({
        ...makeManifest([makeEntry()]),
        expected: invalid,
      });
      expect(result.valid).toBe(false);
      expect(result.errors.length).toBeGreaterThan(0);
    }
  });
});
