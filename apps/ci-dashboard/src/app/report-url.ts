import {
  SCREENSHOT_STATUSES,
  type ScreenshotManifestEntry,
  type ScreenshotPlatform,
  type ScreenshotStatus,
} from './manifest';
import {
  ALL_FILTER,
  SCREENSHOT_THEMES,
  defaultFilters,
  normalizedSearchValue,
  type FilterOptions,
  type ReportFilters,
  type ScreenshotTheme,
} from './report-filters';
import { REPORT_SORT_OPTIONS, type ReportSortKey } from './report-metrics';

export const REPORT_VIEWS = ['matrix', 'gallery', 'changes'] as const;
export type ReportView = (typeof REPORT_VIEWS)[number];

export const VIEWER_MODES = [
  'side-by-side',
  'overlay',
  'diff',
  'blink',
  'current',
  'baseline',
] as const;
export type ViewerMode = (typeof VIEWER_MODES)[number];

export const THEME_FILTERS = [ALL_FILTER, ...SCREENSHOT_THEMES] as const;
export type ThemeFilter = (typeof THEME_FILTERS)[number];

export interface ScreenshotIdentity {
  platform: ScreenshotPlatform;
  app: string;
  device: string;
  state: string;
}

export interface ReportUrlSnapshot {
  filters: ReportFilters;
  sortKey: ReportSortKey;
  view: ReportView;
  screenshot: ScreenshotIdentity | null;
  viewerMode: ViewerMode | null;
}

export interface ReportUrlParseContext {
  entries: readonly ScreenshotManifestEntry[];
  options: FilterOptions;
}

export interface ParsedReportUrlState extends ReportUrlSnapshot {
  screenshotEntry: ScreenshotManifestEntry | null;
  notices: string[];
}

export function screenshotIdentityKey(identity: ScreenshotIdentity): string {
  return `${identity.platform}/${identity.app}/${identity.device}/${identity.state}`;
}

export function encodeScreenshotIdentity(identity: ScreenshotIdentity): string {
  return [identity.platform, identity.app, identity.device, identity.state]
    .map((part) => encodeURIComponent(part))
    .join('/');
}

export function decodeScreenshotIdentity(value: string): ScreenshotIdentity | null {
  const parts = value.split('/');
  if (parts.length !== 4) return null;
  let decoded: string[];
  try {
    decoded = parts.map((part) => decodeURIComponent(part));
  } catch {
    return null;
  }
  if (decoded.some((part) => part.trim() === '')) return null;
  const [platform, app, device, state] = decoded;
  if (platform !== 'web' && platform !== 'mobile') return null;
  return { platform, app, device, state };
}

export function serializeReportUrlState(
  state: ReportUrlSnapshot,
  defaultView: ReportView = 'gallery',
): string {
  const params = new URLSearchParams();
  const filters = state.filters;
  const search = normalizedSearchValue(filters.search);
  if (search) {
    params.set('q', search);
  }
  appendValues(params, 'platform', filters.platforms);
  appendValues(params, 'app', filters.apps);
  appendValues(params, 'device', filters.devices);
  appendValues(params, 'state', filters.states);
  appendValues(params, 'theme', filters.themes);
  appendValues(params, 'status', filters.statuses);
  if (state.sortKey !== 'default') {
    params.set('sort', state.sortKey);
  }
  if (state.view !== defaultView) {
    params.set('view', state.view);
  }
  if (state.screenshot) {
    params.set('shot', encodeScreenshotIdentity(state.screenshot));
    if (state.viewerMode) {
      params.set('mode', state.viewerMode);
    }
  }
  const query = params.toString();
  return query ? `?${query}` : '';
}

function appendValues(params: URLSearchParams, name: string, values: readonly string[]): void {
  for (const value of [...new Set(values)].sort((left, right) => left.localeCompare(right))) {
    params.append(name, value);
  }
}

export function parseReportUrlState(
  search: string,
  context: ReportUrlParseContext,
): ParsedReportUrlState {
  const params = new URLSearchParams(search.startsWith('?') ? search.slice(1) : search);
  const notices: string[] = [];
  const filters = defaultFilters();
  filters.search = normalizedSearchValue(params.get('q') ?? '');
  applyStringFilters(
    'platform',
    params.getAll('platform'),
    context.options.platforms,
    filters.platforms,
    notices,
  );
  applyStringFilters('app', params.getAll('app'), context.options.apps, filters.apps, notices);
  applyStringFilters(
    'device',
    params.getAll('device'),
    context.options.devices,
    filters.devices,
    notices,
  );
  applyStringFilters(
    'state',
    params.getAll('state'),
    context.options.states,
    filters.states,
    notices,
  );
  applyThemeFilters(params.getAll('theme'), context.options.themes, filters.themes, notices);
  applyStatusFilters(params.getAll('status'), filters.statuses, notices);
  const sortKey = parseSortKey(params.get('sort'), notices);
  const view = parseView(params.get('view'), notices);
  const selected = resolveScreenshot(params.get('shot'), context.entries, notices);
  const viewerMode = parseViewerMode(params.get('mode'), selected.entry !== null, notices);
  return {
    filters,
    sortKey,
    view,
    screenshot: selected.identity,
    screenshotEntry: selected.entry,
    viewerMode,
    notices,
  };
}

function applyStringFilters(
  field: 'platform' | 'app' | 'device' | 'state',
  values: readonly string[],
  allowed: readonly string[],
  target: string[],
  notices: string[],
): void {
  const seen = new Set<string>();
  for (const value of values) {
    if (!value || value === ALL_FILTER || seen.has(value)) continue;
    seen.add(value);
    if (allowed.includes(value)) {
      target.push(value);
    } else {
      notices.push(`Unknown ${field} filter "${value}" was ignored.`);
    }
  }
}

function applyThemeFilters(
  values: readonly string[],
  allowedThemes: readonly ScreenshotTheme[],
  target: ScreenshotTheme[],
  notices: string[],
): void {
  const seen = new Set<string>();
  for (const value of values) {
    if (!value || value === ALL_FILTER || seen.has(value)) continue;
    seen.add(value);
    if (!(THEME_FILTERS as readonly string[]).includes(value)) {
      notices.push(`Unknown theme filter "${value}" was ignored.`);
      continue;
    }
    if (!(allowedThemes as readonly string[]).includes(value)) {
      notices.push(`Theme filter "${value}" is unavailable in this report and was ignored.`);
      continue;
    }
    target.push(value as ScreenshotTheme);
  }
}

function applyStatusFilters(
  values: readonly string[],
  target: ScreenshotStatus[],
  notices: string[],
): void {
  const seen = new Set<string>();
  const add = (status: ScreenshotStatus): void => {
    if (!target.includes(status)) target.push(status);
  };
  for (const value of values) {
    if (!value || value === ALL_FILTER || seen.has(value)) continue;
    seen.add(value);
    if (value === 'attention') {
      add('changed');
      add('new');
      add('removed');
      continue;
    }
    if ((SCREENSHOT_STATUSES as readonly string[]).includes(value)) {
      add(value as ScreenshotStatus);
      continue;
    }
    notices.push(`Unknown status filter "${value}" was ignored.`);
  }
}

function parseSortKey(value: string | null, notices: string[]): ReportSortKey {
  if (value === null) return 'default';
  if ((REPORT_SORT_OPTIONS as readonly string[]).includes(value)) {
    return value as ReportSortKey;
  }
  notices.push(`Unknown sort option "${value}" was reset to Default order.`);
  return 'default';
}

function parseView(value: string | null, notices: string[]): ReportView {
  if (value === null) return 'gallery';
  if ((REPORT_VIEWS as readonly string[]).includes(value)) {
    return value as ReportView;
  }
  notices.push(`Unknown view "${value}" was reset to Gallery.`);
  return 'gallery';
}

function resolveScreenshot(
  value: string | null,
  entries: readonly ScreenshotManifestEntry[],
  notices: string[],
): { identity: ScreenshotIdentity | null; entry: ScreenshotManifestEntry | null } {
  if (value === null) return { identity: null, entry: null };
  const identity = decodeScreenshotIdentity(value);
  if (!identity) {
    notices.push('Ignored invalid screenshot link (expected platform/app/device/state).');
    return { identity: null, entry: null };
  }
  const label = screenshotIdentityKey(identity);
  const matches = entries.filter(
    (entry) =>
      entry.platform === identity.platform &&
      entry.app === identity.app &&
      entry.device === identity.device &&
      entry.state === identity.state,
  );
  if (matches.length === 0) {
    notices.push(`Linked screenshot "${label}" is not present in this report.`);
    return { identity: null, entry: null };
  }
  if (matches.length > 1) {
    notices.push(`Linked screenshot "${label}" is ambiguous in this report and was not opened.`);
    return { identity: null, entry: null };
  }
  return { identity, entry: matches[0] };
}

function parseViewerMode(
  value: string | null,
  hasScreenshot: boolean,
  notices: string[],
): ViewerMode | null {
  if (value === null) return null;
  if (!(VIEWER_MODES as readonly string[]).includes(value)) {
    notices.push(`Unknown viewer mode "${value}" was ignored.`);
    return null;
  }
  if (!hasScreenshot) return null;
  return value as ViewerMode;
}
