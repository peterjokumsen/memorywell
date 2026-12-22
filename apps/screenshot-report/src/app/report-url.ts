import {
  SCREENSHOT_STATUSES,
  type ScreenshotManifestEntry,
  type ScreenshotPlatform,
} from './manifest';
import {
  ALL_FILTER,
  defaultFilters,
  type FilterOptions,
  type ReportFilters,
  type StatusFilter,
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

export const THEME_FILTERS = ['all', 'light', 'dark'] as const;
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

type OptionFilterField = 'platform' | 'app' | 'device' | 'state';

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
  appendFilter(params, 'platform', state.filters.platform);
  appendFilter(params, 'app', state.filters.app);
  appendFilter(params, 'device', state.filters.device);
  appendFilter(params, 'state', state.filters.state);
  appendFilter(params, 'theme', state.filters.theme);
  if (state.filters.status !== ALL_FILTER) {
    params.set('status', state.filters.status);
  }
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

function appendFilter(params: URLSearchParams, name: string, value: string): void {
  if (value !== ALL_FILTER) {
    params.set(name, value);
  }
}

export function parseReportUrlState(
  search: string,
  context: ReportUrlParseContext,
): ParsedReportUrlState {
  const params = new URLSearchParams(search.startsWith('?') ? search.slice(1) : search);
  const notices: string[] = [];
  const filters = defaultFilters();
  applyOptionFilter(
    filters,
    'platform',
    params.get('platform'),
    context.options.platforms,
    notices,
  );
  applyOptionFilter(filters, 'app', params.get('app'), context.options.apps, notices);
  applyOptionFilter(filters, 'device', params.get('device'), context.options.devices, notices);
  applyOptionFilter(filters, 'state', params.get('state'), context.options.states, notices);
  applyThemeFilter(filters, params.get('theme'), context.options.themes, notices);
  applyStatusFilter(filters, params.get('status'), notices);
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

function applyOptionFilter(
  filters: ReportFilters,
  field: OptionFilterField,
  value: string | null,
  allowed: string[],
  notices: string[],
): void {
  if (value === null || value === ALL_FILTER) return;
  if (allowed.includes(value)) {
    filters[field] = value;
    return;
  }
  notices.push(`Unknown ${field} filter "${value}" was reset to All.`);
}

function applyThemeFilter(
  filters: ReportFilters,
  value: string | null,
  allowedThemes: string[],
  notices: string[],
): void {
  if (value === null || value === ALL_FILTER) return;
  if (!(THEME_FILTERS as readonly string[]).includes(value)) {
    notices.push(`Unknown theme filter "${value}" was reset to All.`);
    return;
  }
  if (!allowedThemes.includes(value)) {
    notices.push(`Theme filter "${value}" is unavailable in this report and was reset to All.`);
    return;
  }
  filters.theme = value;
}

function applyStatusFilter(filters: ReportFilters, value: string | null, notices: string[]): void {
  if (value === null || value === ALL_FILTER) return;
  if (value === 'attention' || (SCREENSHOT_STATUSES as readonly string[]).includes(value)) {
    filters.status = value as StatusFilter;
    return;
  }
  notices.push(`Unknown status filter "${value}" was reset to All.`);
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
