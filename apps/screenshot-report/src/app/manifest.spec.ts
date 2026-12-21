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
});
