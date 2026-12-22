import { describe, expect, it } from 'vitest';
import type { ScreenshotManifestEntry } from './manifest';
import {
  ALL_FILTER,
  defaultFilters,
  entryTheme,
  filterEntries,
  filterOptions,
  groupEntries,
  hasActiveFilters,
  matchesStatus,
} from './report-filters';

const entries: ScreenshotManifestEntry[] = [
  {
    platform: 'web',
    app: 'web-dashboard',
    device: 'pixel-7',
    state: 'error',
    status: 'removed',
    images: { previous: 'images/previous/web-dashboard/pixel-7/error.png' },
  },
  {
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
    diffPixels: 10,
    comparisonPixels: 100,
  },
  {
    platform: 'web',
    app: 'web-shell',
    device: 'desktop-chrome',
    state: 'populated',
    status: 'unchanged',
    images: { current: 'images/current/web-shell/desktop-chrome/populated.png' },
  },
  {
    platform: 'mobile',
    app: 'mobile-app',
    device: 'iphone-15',
    state: 'ready',
    status: 'new',
    images: { current: 'images/current/mobile-app/iphone-15/ready.png' },
  },
];

describe('report filters', () => {
  it('matches status filters including changed/new/removed only', () => {
    expect(matchesStatus('unchanged', 'all')).toBe(true);
    expect(matchesStatus('unchanged', 'attention')).toBe(false);
    expect(matchesStatus('new', 'attention')).toBe(true);
    expect(matchesStatus('changed', 'changed')).toBe(true);
    expect(matchesStatus('changed', 'removed')).toBe(false);
  });

  it('filters by every dimension', () => {
    expect(filterEntries(entries, defaultFilters())).toHaveLength(4);
    expect(
      filterEntries(entries, { ...defaultFilters(), platform: 'mobile' }).map((entry) => entry.app),
    ).toEqual(['mobile-app']);
    expect(filterEntries(entries, { ...defaultFilters(), app: 'web-dashboard' })).toHaveLength(2);
    expect(filterEntries(entries, { ...defaultFilters(), device: 'desktop-chrome' })).toHaveLength(
      2,
    );
    expect(
      filterEntries(entries, { ...defaultFilters(), state: 'error' }).map((entry) => entry.state),
    ).toEqual(['error']);
    expect(
      filterEntries(entries, { ...defaultFilters(), status: 'attention' }).map(
        (entry) => entry.status,
      ),
    ).toEqual(['removed', 'changed', 'new']);
  });

  it('groups sorted entries by platform, app, and device', () => {
    const groups = groupEntries(entries);

    expect(
      groups.map(
        (group) => `${group.platform}/${group.app}/${group.device}/${group.entries.length}`,
      ),
    ).toEqual([
      'mobile/mobile-app/iphone-15/1',
      'web/web-dashboard/desktop-chrome/1',
      'web/web-dashboard/pixel-7/1',
      'web/web-shell/desktop-chrome/1',
    ]);
  });

  it('filters by theme derived from dark state variants without altering status semantics', () => {
    const dark = {
      ...entries[2],
      app: 'web-dashboard',
      device: 'desktop-chrome',
      state: 'populated-dark',
    };
    expect(entryTheme(dark)).toBe('dark');
    expect(entryTheme(entries[2])).toBe('light');
    expect(
      filterEntries([...entries, dark], { ...defaultFilters(), theme: 'dark' }).map(
        (entry) => entry.state,
      ),
    ).toEqual(['populated-dark']);
    expect(filterEntries([...entries, dark], { ...defaultFilters(), theme: 'light' })).toHaveLength(
      4,
    );
  });

  it('returns sorted unique filter options and active state', () => {
    expect(filterOptions(entries)).toEqual({
      platforms: ['mobile', 'web'],
      apps: ['mobile-app', 'web-dashboard', 'web-shell'],
      devices: ['desktop-chrome', 'iphone-15', 'pixel-7'],
      states: ['error', 'populated', 'ready'],
      themes: ['light'],
    });
    expect(hasActiveFilters(defaultFilters())).toBe(false);
    expect(hasActiveFilters({ ...defaultFilters(), status: 'changed' })).toBe(true);
    expect(hasActiveFilters({ ...defaultFilters(), theme: 'dark' })).toBe(true);
    expect(hasActiveFilters({ ...defaultFilters(), platform: ALL_FILTER })).toBe(false);
  });
});
