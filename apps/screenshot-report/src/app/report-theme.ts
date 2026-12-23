export const REPORT_THEME_PREFERENCES = ['system', 'light', 'dark'] as const;
export type ReportThemePreference = (typeof REPORT_THEME_PREFERENCES)[number];
export type ResolvedReportTheme = 'light' | 'dark';

export const REPORT_THEME_STORAGE_KEY = 'mw-screenshot-report-theme';
export const REPORT_THEME_ATTRIBUTE = 'data-report-theme';
const DARK_COLOR_SCHEME_QUERY = '(prefers-color-scheme: dark)';

interface StorageLike {
  getItem(key: string): string | null;
  setItem(key: string, value: string): void;
}

interface MediaQueryListLike {
  matches: boolean;
  addEventListener?: (type: 'change', listener: (event: MediaQueryListEvent) => void) => void;
  removeEventListener?: (type: 'change', listener: (event: MediaQueryListEvent) => void) => void;
  addListener?: (listener: (event: MediaQueryListEvent) => void) => void;
  removeListener?: (listener: (event: MediaQueryListEvent) => void) => void;
}

interface ViewportLike {
  matchMedia?: (query: string) => MediaQueryListLike;
}

function isReportThemePreference(value: unknown): value is ReportThemePreference {
  return (
    typeof value === 'string' && (REPORT_THEME_PREFERENCES as readonly string[]).includes(value)
  );
}

function defaultStorage(): StorageLike | null {
  if (typeof localStorage === 'undefined') return null;
  return localStorage;
}

function defaultViewport(): ViewportLike | null {
  if (typeof window === 'undefined') return null;
  return window;
}

export function readStoredReportTheme(
  storage: StorageLike | null = defaultStorage(),
): ReportThemePreference {
  if (!storage) return 'system';
  try {
    const stored = storage.getItem(REPORT_THEME_STORAGE_KEY);
    return isReportThemePreference(stored) ? stored : 'system';
  } catch {
    return 'system';
  }
}

export function persistReportTheme(
  preference: ReportThemePreference,
  storage: StorageLike | null = defaultStorage(),
): boolean {
  if (!storage) return false;
  try {
    storage.setItem(REPORT_THEME_STORAGE_KEY, preference);
    return true;
  } catch {
    return false;
  }
}

export function getSystemReportTheme(
  viewport: ViewportLike | null = defaultViewport(),
): ResolvedReportTheme {
  if (!viewport || typeof viewport.matchMedia !== 'function') return 'light';
  try {
    return viewport.matchMedia(DARK_COLOR_SCHEME_QUERY).matches ? 'dark' : 'light';
  } catch {
    return 'light';
  }
}

export function resolveReportTheme(
  preference: ReportThemePreference,
  systemTheme: ResolvedReportTheme,
): ResolvedReportTheme {
  return preference === 'system' ? systemTheme : preference;
}

export function applyReportTheme(
  theme: ResolvedReportTheme,
  targetDocument: Document | null = typeof document === 'undefined' ? null : document,
): void {
  if (!targetDocument?.documentElement) return;
  targetDocument.documentElement.setAttribute(REPORT_THEME_ATTRIBUTE, theme);
  targetDocument.documentElement.style.colorScheme = theme;
}

export function watchSystemReportTheme(
  onChange: (theme: ResolvedReportTheme) => void,
  viewport: ViewportLike | null = defaultViewport(),
): () => void {
  if (!viewport || typeof viewport.matchMedia !== 'function') return () => undefined;
  let query: MediaQueryListLike;
  try {
    query = viewport.matchMedia(DARK_COLOR_SCHEME_QUERY);
  } catch {
    return () => undefined;
  }
  const listener = (event: MediaQueryListEvent): void => {
    onChange(event.matches ? 'dark' : 'light');
  };
  if (typeof query.addEventListener === 'function') {
    query.addEventListener('change', listener);
    return () => query.removeEventListener?.('change', listener);
  }
  if (typeof query.addListener === 'function') {
    query.addListener(listener);
    return () => query.removeListener?.(listener);
  }
  return () => undefined;
}
