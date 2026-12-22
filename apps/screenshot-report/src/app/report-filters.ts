import type {
  ExpectedScreenshotScenario,
  ScreenshotManifestEntry,
  ScreenshotPlatform,
  ScreenshotStatus,
} from './manifest';

export const ALL_FILTER = 'all';
export const SCREENSHOT_THEMES = ['light', 'dark'] as const;
export type ScreenshotTheme = (typeof SCREENSHOT_THEMES)[number];
export type ThemeFilter = typeof ALL_FILTER | ScreenshotTheme;
export type FilterField = 'platform' | 'app' | 'device' | 'state' | 'theme' | 'status';
export type ActiveFilterField = FilterField | 'search';

export interface ReportFilters {
  search: string;
  platforms: string[];
  apps: string[];
  devices: string[];
  states: string[];
  themes: ScreenshotTheme[];
  statuses: ScreenshotStatus[];
}

export interface ReportGroup {
  platform: ScreenshotPlatform;
  app: string;
  device: string;
  entries: ScreenshotManifestEntry[];
}

export interface ReportDeviceGroup {
  device: string;
  entries: ScreenshotManifestEntry[];
}

export interface ReportAppGroup {
  platform: ScreenshotPlatform;
  app: string;
  devices: ReportDeviceGroup[];
  entries: ScreenshotManifestEntry[];
}

export interface FilterOptions {
  platforms: string[];
  apps: string[];
  devices: string[];
  states: string[];
  themes: ScreenshotTheme[];
}

export type ActiveFilterChip =
  | { field: 'search'; value: string; label: string }
  | { field: FilterField; value: string; label: string };

export interface AppCount {
  platform: ScreenshotPlatform;
  app: string;
  count: number;
}

export interface SearchableIdentity {
  platform: string;
  app: string;
  device: string;
  state: string;
}

type ExpectedScenarios = readonly ExpectedScreenshotScenario[] | undefined;

export function defaultFilters(): ReportFilters {
  return {
    search: '',
    platforms: [],
    apps: [],
    devices: [],
    states: [],
    themes: [],
    statuses: [],
  };
}

export function matchesStatus(
  status: ScreenshotStatus,
  statuses: readonly ScreenshotStatus[],
): boolean {
  return statuses.length === 0 || statuses.includes(status);
}

/**
 * Legacy screenshot-content theme mapping retained for manifests without
 * capture theme metadata: states ending in `-dark` are dark captures.
 */
export function entryTheme(entry: Pick<ScreenshotManifestEntry, 'state'>): ScreenshotTheme {
  return entry.state.toLowerCase().endsWith('-dark') ? 'dark' : 'light';
}

export function resolveEntryTheme(
  entry: SearchableIdentity,
  expected: ExpectedScenarios = [],
): ScreenshotTheme {
  const scenario = (expected ?? []).find(
    (candidate) =>
      candidate.platform === entry.platform &&
      candidate.app === entry.app &&
      candidate.device === entry.device &&
      candidate.state === entry.state,
  );
  if (scenario?.theme === 'light' || scenario?.theme === 'dark') {
    return scenario.theme;
  }
  return entryTheme(entry);
}

export function normalizedSearchValue(search: string): string {
  return search.trim();
}

function searchTerms(search: string): string[] {
  const normalized = normalizedSearchValue(search).toLowerCase();
  if (!normalized) return [];
  return normalized.split(/\s+/).filter(Boolean);
}

/**
 * Search semantics: normalized whitespace-separated terms are ANDed together;
 * each term matches case-insensitively when it is a substring of any identity
 * field or of the full `platform/app/device/state` identity.
 */
export function matchesSearch(entry: SearchableIdentity, search: string): boolean {
  const terms = searchTerms(search);
  if (terms.length === 0) return true;
  const fields = [entry.platform, entry.app, entry.device, entry.state];
  const identity = fields.join('/').toLowerCase();
  const normalizedFields = fields.map((field) => field.toLowerCase());
  return terms.every(
    (term) => identity.includes(term) || normalizedFields.some((field) => field.includes(term)),
  );
}

/**
 * Filter semantics: fields are ANDed together; selected values within one
 * field are ORed together; empty selections mean All. Search terms are ANDed
 * and evaluated against each screenshot identity.
 */
export function matchesFilters(
  entry: ScreenshotManifestEntry,
  filters: ReportFilters,
  expected: ExpectedScenarios = [],
): boolean {
  return (
    matchesSearch(entry, filters.search) &&
    (filters.platforms.length === 0 || filters.platforms.includes(entry.platform)) &&
    (filters.apps.length === 0 || filters.apps.includes(entry.app)) &&
    (filters.devices.length === 0 || filters.devices.includes(entry.device)) &&
    (filters.states.length === 0 || filters.states.includes(entry.state)) &&
    (filters.themes.length === 0 || filters.themes.includes(resolveEntryTheme(entry, expected))) &&
    matchesStatus(entry.status, filters.statuses)
  );
}

export function filterEntries(
  entries: readonly ScreenshotManifestEntry[],
  filters: ReportFilters,
  expected: ExpectedScenarios = [],
): ScreenshotManifestEntry[] {
  return entries.filter((entry) => matchesFilters(entry, filters, expected));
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
    return left.status.localeCompare(right.status);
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

export function groupEntriesByApp(entries: readonly ScreenshotManifestEntry[]): ReportAppGroup[] {
  const groups: ReportAppGroup[] = [];
  for (const entry of entries) {
    let appGroup = groups.find(
      (candidate) => candidate.platform === entry.platform && candidate.app === entry.app,
    );
    if (!appGroup) {
      appGroup = {
        platform: entry.platform,
        app: entry.app,
        devices: [],
        entries: [],
      };
      groups.push(appGroup);
    }
    appGroup.entries.push(entry);
    let deviceGroup = appGroup.devices.find((candidate) => candidate.device === entry.device);
    if (!deviceGroup) {
      deviceGroup = { device: entry.device, entries: [] };
      appGroup.devices.push(deviceGroup);
    }
    deviceGroup.entries.push(entry);
  }
  return groups;
}

export function filterOptions(
  entries: readonly ScreenshotManifestEntry[],
  expected: ExpectedScenarios = [],
): FilterOptions {
  const unique = (values: Iterable<string>): string[] =>
    [...new Set(values)].sort((left, right) => left.localeCompare(right));
  const scenarios = expected ?? [];
  return {
    platforms: unique([
      ...entries.map((entry) => entry.platform),
      ...scenarios.map((scenario) => scenario.platform),
    ]),
    apps: unique([
      ...entries.map((entry) => entry.app),
      ...scenarios.map((scenario) => scenario.app),
    ]),
    devices: unique([
      ...entries.map((entry) => entry.device),
      ...scenarios.map((scenario) => scenario.device),
    ]),
    states: unique([
      ...entries.map((entry) => entry.state),
      ...scenarios.map((scenario) => scenario.state),
    ]),
    themes: unique([
      ...entries.map((entry) => resolveEntryTheme(entry, expected)),
      ...scenarios
        .map((scenario) => scenario.theme)
        .filter((theme): theme is ScreenshotTheme => theme === 'light' || theme === 'dark'),
    ]) as ScreenshotTheme[],
  };
}

export function hasActiveFilters(filters: ReportFilters): boolean {
  return (
    normalizedSearchValue(filters.search).length > 0 ||
    filters.platforms.length > 0 ||
    filters.apps.length > 0 ||
    filters.devices.length > 0 ||
    filters.states.length > 0 ||
    filters.themes.length > 0 ||
    filters.statuses.length > 0
  );
}

export function activeFilterChips(filters: ReportFilters): ActiveFilterChip[] {
  const chips: ActiveFilterChip[] = [];
  const search = normalizedSearchValue(filters.search);
  if (search) {
    chips.push({ field: 'search', value: search, label: `Search: ${search}` });
  }
  const addValues = (field: FilterField, values: readonly string[], prefix: string): void => {
    for (const value of [...new Set(values)].sort((left, right) => left.localeCompare(right))) {
      chips.push({ field, value, label: `${prefix}: ${value}` });
    }
  };
  addValues('platform', filters.platforms, 'Platform');
  addValues('app', filters.apps, 'App');
  addValues('device', filters.devices, 'Device');
  addValues('state', filters.states, 'State');
  addValues('theme', filters.themes, 'Screenshot theme');
  addValues('status', filters.statuses, 'Status');
  return chips;
}

export function filteredAppCounts(
  entries: readonly ScreenshotManifestEntry[],
  filters: ReportFilters,
  expected: ExpectedScenarios = [],
): AppCount[] {
  const withoutAppFilter = { ...filters, apps: [] };
  const counts = new Map<string, AppCount>();
  for (const entry of filterEntries(entries, withoutAppFilter, expected)) {
    const key = `${entry.platform}/${entry.app}`;
    const current = counts.get(key);
    if (current) {
      current.count += 1;
    } else {
      counts.set(key, { platform: entry.platform, app: entry.app, count: 1 });
    }
  }
  return [...counts.values()].sort(
    (left, right) =>
      left.platform.localeCompare(right.platform) || left.app.localeCompare(right.app),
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
