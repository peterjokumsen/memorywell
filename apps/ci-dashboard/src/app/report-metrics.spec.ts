import { describe, expect, it } from 'vitest';
import type { ScreenshotManifestEntry } from './manifest';
import { changePercent, formatChangePercent, metricLabel, sortEntries } from './report-metrics';

function entry(overrides: Partial<ScreenshotManifestEntry>): ScreenshotManifestEntry {
  return {
    platform: 'web',
    app: 'web-dashboard',
    device: 'desktop-chrome',
    state: 'populated',
    status: 'changed',
    images: {
      current: 'images/current/a.png',
      previous: 'images/previous/a.png',
      diff: 'images/diff/a.png',
    },
    diffPixels: 10,
    comparisonPixels: 100,
    ...overrides,
  };
}

describe('change magnitude metrics', () => {
  it('computes percentages for valid counts and preserves tiny nonzero changes', () => {
    expect(changePercent(entry({ diffPixels: 25, comparisonPixels: 100 }))).toBe(25);
    expect(changePercent(entry({ diffPixels: 1, comparisonPixels: 1_000_000 }))).toBe(0.0001);
    expect(formatChangePercent(entry({ diffPixels: 1, comparisonPixels: 1_000_000 }))).toBe(
      '0.0001%',
    );
    expect(metricLabel(entry({ diffPixels: 1, comparisonPixels: 1_000_000 }))).toContain(
      '1 of 1,000,000 pixels changed (0.0001%)',
    );
  });

  it('never renders a valid positive change as zero for large full-HD comparisons', () => {
    const fullHd = entry({ diffPixels: 1, comparisonPixels: 8_294_400 });
    expect(changePercent(fullHd)).toBeCloseTo(100 / 8_294_400, 12);
    expect(formatChangePercent(fullHd)).toBe('0.000012%');
    expect(formatChangePercent(fullHd)).not.toContain('0.0000%');
    expect(metricLabel(fullHd)).toBe('1 of 8,294,400 pixels changed (0.000012%)');
    const extremelyTiny = entry({ diffPixels: 1, comparisonPixels: 1e23 });
    expect(formatChangePercent(extremelyTiny)).toBe('>0% (below 0.00000000000000000001%)');
  });

  it('never divides by zero or presents missing/invalid metrics as zero', () => {
    for (const value of [
      entry({ diffPixels: 0, comparisonPixels: 100 }),
      entry({ diffPixels: 1, comparisonPixels: 0 }),
      entry({ diffPixels: 10, comparisonPixels: undefined }),
      entry({ diffPixels: undefined, comparisonPixels: 100 }),
      entry({ diffPixels: 101, comparisonPixels: 100 }),
      entry({ diffPixels: -1, comparisonPixels: 100 }),
      entry({ diffPixels: 1.5, comparisonPixels: 100 }),
      entry({ status: 'unchanged' }),
    ]) {
      expect(changePercent(value)).toBeNull();
    }
    expect(formatChangePercent(entry({ comparisonPixels: 0 }))).toBe('Unavailable');
    expect(metricLabel(entry({ diffPixels: undefined, comparisonPixels: 100 }))).toBe(
      'Comparison metrics unavailable',
    );
  });

  it('labels new, removed and unchanged entries separately', () => {
    expect(metricLabel(entry({ status: 'new' }))).toBe('New screenshot — no baseline comparison');
    expect(metricLabel(entry({ status: 'removed' }))).toBe('Removed screenshot — baseline only');
    expect(metricLabel(entry({ status: 'unchanged' }))).toBe('No visual change detected');
  });
});

describe('sortEntries', () => {
  const small = entry({
    app: 'web-dashboard',
    state: 'small',
    diffPixels: 1,
    comparisonPixels: 100,
  });
  const large = entry({
    app: 'web-timeline',
    state: 'large',
    diffPixels: 50,
    comparisonPixels: 100,
  });
  const tieB = entry({
    app: 'web-review',
    state: 'tie-b',
    diffPixels: 25,
    comparisonPixels: 100,
  });
  const tieA = entry({
    app: 'web-admin',
    state: 'tie-a',
    diffPixels: 25,
    comparisonPixels: 100,
  });
  const invalid = entry({
    app: 'web-integrations',
    state: 'invalid',
    diffPixels: 25,
    comparisonPixels: 0,
  });
  const newly = entry({ app: 'web-shell', state: 'new', status: 'new' });
  const removed = entry({ app: 'web-capture', state: 'removed', status: 'removed' });
  const unchanged = entry({ app: 'web-dashboard', state: 'unchanged', status: 'unchanged' });
  const mixed = [newly, small, removed, invalid, large, unchanged, tieB, tieA];

  it('sorts largest and smallest changes deterministically with unavailable entries last', () => {
    const largest = sortEntries(mixed, 'largest-change').map((item) => item.state);
    expect(largest.slice(0, 4)).toEqual(['large', 'tie-a', 'tie-b', 'small']);
    expect(largest.slice(4)).toEqual(['invalid', 'unchanged', 'new', 'removed']);

    const smallest = sortEntries(mixed, 'smallest-change').map((item) => item.state);
    expect(smallest.slice(0, 4)).toEqual(['small', 'tie-a', 'tie-b', 'large']);
    expect(smallest.slice(4)).toEqual(['invalid', 'unchanged', 'new', 'removed']);
  });

  it('sorts by app, device and status deterministically', () => {
    expect(sortEntries(mixed, 'app').map((item) => item.app)).toEqual([
      'web-admin',
      'web-capture',
      'web-dashboard',
      'web-dashboard',
      'web-integrations',
      'web-review',
      'web-shell',
      'web-timeline',
    ]);
    expect(sortEntries(mixed, 'status').map((item) => item.status)).toEqual([
      'changed',
      'changed',
      'changed',
      'changed',
      'changed',
      'unchanged',
      'new',
      'removed',
    ]);
    expect(sortEntries([large, small], 'device').map((item) => item.state)).toEqual([
      'small',
      'large',
    ]);
  });

  it('preserves source order for default and handles empty results', () => {
    expect(sortEntries(mixed, 'default').map((item) => item.state)).toEqual(
      mixed.map((item) => item.state),
    );
    expect(sortEntries([], 'largest-change')).toEqual([]);
  });
});
