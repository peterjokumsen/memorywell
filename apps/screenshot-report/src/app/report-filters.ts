import type { ScreenshotManifestEntry, ScreenshotPlatform, ScreenshotStatus } from './manifest';

export const ALL_FILTER = 'all';
export type StatusFilter = typeof ALL_FILTER | ScreenshotStatus | 'attention';
export type FilterField = 'platform' | 'app' | 'device' | 'state' | 'status';

export interface ReportFilters {
  platform: string;
  app: string;
  device: string;
  state: string;
  status: StatusFilter;
}

export interface ReportGroup {
  platform: ScreenshotPlatform;
  app: string;
  device: string;
  entries: ScreenshotManifestEntry[];
}

export interface FilterOptions {
  platforms: string[];
  apps: string[];
  devices: string[];
  states: string[];
}

export function defaultFilters(): ReportFilters {
  return {
    platform: ALL_FILTER,
    app: ALL_FILTER,
    device: ALL_FILTER,
    state: ALL_FILTER,
    status: 'all',
  };
}

export function matchesStatus(status: ScreenshotStatus, filter: StatusFilter): boolean {
  if (filter === ALL_FILTER) {
    return true;
  }
  if (filter === 'attention') {
    return status !== 'unchanged';
  }
  return status === filter;
}

export function matchesFilters(entry: ScreenshotManifestEntry, filters: ReportFilters): boolean {
  return (
    (filters.platform === ALL_FILTER || entry.platform === filters.platform) &&
    (filters.app === ALL_FILTER || entry.app === filters.app) &&
    (filters.device === ALL_FILTER || entry.device === filters.device) &&
    (filters.state === ALL_FILTER || entry.state === filters.state) &&
    matchesStatus(entry.status, filters.status)
  );
}

export function filterEntries(
  entries: readonly ScreenshotManifestEntry[],
  filters: ReportFilters,
): ScreenshotManifestEntry[] {
  return entries.filter((entry) => matchesFilters(entry, filters));
}

export function groupEntries(entries: readonly ScreenshotManifestEntry[]): ReportGroup[] {
  const sorted = [...entries].sort((left, right) => {
    const fields = ['platform', 'app', 'device', 'state'] as const;
    for (const field of fields) {
      const comparison = left[field].localeCompare(right[field]);
      if (comparison !== 0) {
        return comparison;
      }
    }
    return 0;
  });
  const groups: ReportGroup[] = [];
  for (const entry of sorted) {
    const current = groups.at(-1);
    if (
      current?.platform === entry.platform &&
      current.app === entry.app &&
      current.device === entry.device
    ) {
      current.entries.push(entry);
    } else {
      groups.push({
        platform: entry.platform,
        app: entry.app,
        device: entry.device,
        entries: [entry],
      });
    }
  }
  return groups;
}

export function filterOptions(entries: readonly ScreenshotManifestEntry[]): FilterOptions {
  const unique = (values: Iterable<string>): string[] =>
    [...new Set(values)].sort((left, right) => left.localeCompare(right));
  return {
    platforms: unique(entries.map((entry) => entry.platform)),
    apps: unique(entries.map((entry) => entry.app)),
    devices: unique(entries.map((entry) => entry.device)),
    states: unique(entries.map((entry) => entry.state)),
  };
}

export function hasActiveFilters(filters: ReportFilters): boolean {
  return (
    filters.platform !== ALL_FILTER ||
    filters.app !== ALL_FILTER ||
    filters.device !== ALL_FILTER ||
    filters.state !== ALL_FILTER ||
    filters.status !== ALL_FILTER
  );
}

export function groupEntriesInOrder(entries: readonly ScreenshotManifestEntry[]): ReportGroup[] {
  const groups = new Map<string, ReportGroup>();
  for (const entry of entries) {
    const key = `${entry.platform}/${entry.app}/${entry.device}`;
    const existing = groups.get(key);
    if (existing) {
      existing.entries.push(entry);
    } else {
      groups.set(key, {
        platform: entry.platform,
        app: entry.app,
        device: entry.device,
        entries: [entry],
      });
    }
  }
  return [...groups.values()];
}
