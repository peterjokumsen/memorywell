import { describe, expect, it } from 'vitest';
import type { ScreenshotManifestEntry } from './manifest';
import { ALL_FILTER, defaultFilters, filterOptions } from './report-filters';
import {
  encodeScreenshotIdentity,
  parseReportUrlState,
  serializeReportUrlState,
  type ReportUrlSnapshot,
} from './report-url';

const baseEntry: ScreenshotManifestEntry = {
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
  diffPixels: 25,
  comparisonPixels: 100,
};

function context(entries: ScreenshotManifestEntry[] = [baseEntry]) {
  return { entries, options: filterOptions(entries) };
}

describe('report URL state', () => {
  it('serializes defaults as an empty query and round-trips encoded values and stable screenshot identity', () => {
    const defaults: ReportUrlSnapshot = {
      filters: defaultFilters(),
      sortKey: 'default',
      view: 'gallery',
      screenshot: null,
      viewerMode: null,
    };
    expect(serializeReportUrlState(defaults)).toBe('');

    const weirdEntry: ScreenshotManifestEntry = {
      ...baseEntry,
      platform: 'mobile',
      app: 'web & chat / ü',
      device: 'desk top',
      state: 'prüfung-dark',
    };
    const snapshot: ReportUrlSnapshot = {
      filters: {
        platform: 'mobile',
        app: weirdEntry.app,
        device: weirdEntry.device,
        state: weirdEntry.state,
        theme: 'dark',
        status: 'attention',
      },
      sortKey: 'largest-change',
      view: 'changes',
      screenshot: {
        platform: weirdEntry.platform,
        app: weirdEntry.app,
        device: weirdEntry.device,
        state: weirdEntry.state,
      },
      viewerMode: 'overlay',
    };
    const serialized = serializeReportUrlState(snapshot);
    expect(serialized.startsWith('?')).toBe(true);
    expect(serialized).toContain('%26');
    expect(serialized).toContain('%2F');
    expect(serialized).not.toContain(' ');

    const raw = new URLSearchParams(serialized.slice(1));
    expect(raw.get('platform')).toBe('mobile');
    expect(raw.get('app')).toBe(weirdEntry.app);
    expect(raw.get('shot')).toBe(
      encodeScreenshotIdentity({
        platform: weirdEntry.platform,
        app: weirdEntry.app,
        device: weirdEntry.device,
        state: weirdEntry.state,
      }),
    );
    expect(raw.get('shot')).not.toMatch(/^[0-9]+$/);

    const parsed = parseReportUrlState(serialized, context([weirdEntry]));
    expect(parsed.notices).toEqual([]);
    expect(parsed.filters).toEqual(snapshot.filters);
    expect(parsed.sortKey).toBe('largest-change');
    expect(parsed.view).toBe('changes');
    expect(parsed.viewerMode).toBe('overlay');
    expect(parsed.screenshot).toEqual(snapshot.screenshot);
    expect(parsed.screenshotEntry).toBe(weirdEntry);

    const galleryForMatrixDefault = serializeReportUrlState(
      { ...snapshot, view: 'gallery', screenshot: null, viewerMode: null },
      'matrix',
    );
    expect(galleryForMatrixDefault).toContain('view=gallery');
    const matrixForMatrixDefault = serializeReportUrlState(
      { ...snapshot, view: 'matrix', screenshot: null, viewerMode: null },
      'matrix',
    );
    expect(matrixForMatrixDefault).not.toContain('view=');
  });

  it('restores legacy filter-only links and ignores unknown query fields', () => {
    const parsed = parseReportUrlState('?platform=web&status=changed&utm_source=email', context());
    expect(parsed.notices).toEqual([]);
    expect(parsed.filters).toEqual({
      ...defaultFilters(),
      platform: 'web',
      status: 'changed',
    });
    expect(parsed.sortKey).toBe('default');
    expect(parsed.view).toBe('gallery');
    expect(parsed.screenshotEntry).toBeNull();
  });

  it('reports clear fallback notices and resets invalid known fields', () => {
    const parsed = parseReportUrlState(
      '?platform=desktop&app=missing&device=unknown&state=gone&theme=sepia&status=weird&sort=random&view=table&mode=zoom&shot=0',
      context(),
    );
    expect(parsed.filters).toEqual(defaultFilters());
    expect(parsed.sortKey).toBe('default');
    expect(parsed.view).toBe('gallery');
    expect(parsed.screenshotEntry).toBeNull();
    const text = parsed.notices.join('\n');
    for (const expected of [
      'Unknown platform filter "desktop" was reset to All.',
      'Unknown app filter "missing" was reset to All.',
      'Unknown device filter "unknown" was reset to All.',
      'Unknown state filter "gone" was reset to All.',
      'Unknown theme filter "sepia" was reset to All.',
      'Unknown status filter "weird" was reset to All.',
      'Unknown sort option "random" was reset to Default order.',
      'Unknown view "table" was reset to Gallery.',
      'Unknown viewer mode "zoom" was ignored.',
      'Ignored invalid screenshot link',
    ]) {
      expect(text).toContain(expected);
    }
  });

  it('distinguishes missing, removed and ambiguous screenshot links without opening the wrong entry', () => {
    const removedEntry: ScreenshotManifestEntry = {
      ...baseEntry,
      state: 'removed-state',
      status: 'removed',
      images: { previous: 'images/previous/web-dashboard/desktop-chrome/removed.png' },
    };
    const removedCtx = context([baseEntry, removedEntry]);

    const removed = parseReportUrlState(
      '?shot=web%2Fweb-dashboard%2Fdesktop-chrome%2Fremoved-state&mode=baseline',
      removedCtx,
    );
    expect(removed.screenshotEntry).toBe(removedEntry);
    expect(removed.viewerMode).toBe('baseline');

    const missing = parseReportUrlState(
      '?shot=web%2Fweb-dashboard%2Fdesktop-chrome%2Fmissing-state',
      removedCtx,
    );
    expect(missing.screenshotEntry).toBeNull();
    expect(missing.notices.join(' ')).toContain('is not present in this report');

    const ambiguous = parseReportUrlState(
      '?shot=web%2Fweb-dashboard%2Fdesktop-chrome%2Fpopulated',
      context([baseEntry, { ...baseEntry }]),
    );
    expect(ambiguous.screenshotEntry).toBeNull();
    expect(ambiguous.notices.join(' ')).toContain('is ambiguous in this report');

    const darkUnavailable = parseReportUrlState('?theme=dark', context([baseEntry]));
    expect(darkUnavailable.filters.theme).toBe(ALL_FILTER);
    expect(darkUnavailable.notices.join(' ')).toContain('unavailable in this report');
  });
});
