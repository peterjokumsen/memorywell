import '../report-theme.js';

export const REPORT_THEME_PREFERENCES = ['system', 'light', 'dark'] as const;
export type ReportThemePreference = (typeof REPORT_THEME_PREFERENCES)[number];
export type ResolvedReportTheme = 'light' | 'dark';

export const REPORT_THEME_STORAGE_KEY = 'mw-screenshot-report-theme';
export const REPORT_THEME_ATTRIBUTE = 'data-report-theme';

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

export interface ViewportLike {
  matchMedia?: (query: string) => MediaQueryListLike;
}

export interface ThemeControllerOptions {
  storage?: StorageLike | null;
  viewport?: ViewportLike | null;
  document?: Document | null;
  eventTarget?: Pick<Window, 'addEventListener' | 'removeEventListener'> | null;
}

export interface ReportThemeController {
  getPreference(): ReportThemePreference;
  getResolvedTheme(): ResolvedReportTheme;
  setPreference(preference: ReportThemePreference): boolean;
  refresh(): void;
  subscribe(
    listener: (theme: ResolvedReportTheme, preference: ReportThemePreference) => void,
  ): () => void;
  dispose(): void;
}

interface RuntimeApi {
  isPreference(value: unknown): value is ReportThemePreference;
  readStoredPreference(storage?: StorageLike | null): ReportThemePreference;
  persistPreference(preference: ReportThemePreference, storage?: StorageLike | null): boolean;
  getSystemTheme(viewport?: ViewportLike | null): ResolvedReportTheme;
  resolveTheme(
    preference: ReportThemePreference,
    systemTheme: ResolvedReportTheme,
  ): ResolvedReportTheme;
  applyTheme(theme: ResolvedReportTheme, targetDocument?: Document | null): void;
  watchSystemTheme(
    onChange: (theme: ResolvedReportTheme) => void,
    viewport?: ViewportLike | null,
  ): () => void;
  applyStoredReportTheme(options?: ThemeControllerOptions): {
    preference: ReportThemePreference;
    theme: ResolvedReportTheme;
  };
  createReportThemeController(options?: ThemeControllerOptions): ReportThemeController;
  initReportTheme(options?: ThemeControllerOptions): ReportThemeController;
  disposeReportTheme(): void;
}

function runtime(): RuntimeApi {
  const api = (globalThis as { MemoryWellReportTheme?: RuntimeApi }).MemoryWellReportTheme;
  if (!api) throw new Error('MemoryWell report theme runtime is unavailable.');
  return api;
}

export function readStoredReportTheme(
  storage: StorageLike | null = typeof localStorage === 'undefined' ? null : localStorage,
): ReportThemePreference {
  return runtime().readStoredPreference(storage);
}

export function persistReportTheme(
  preference: ReportThemePreference,
  storage: StorageLike | null = typeof localStorage === 'undefined' ? null : localStorage,
): boolean {
  return runtime().persistPreference(preference, storage);
}

export function getSystemReportTheme(
  viewport: ViewportLike | null = typeof window === 'undefined' ? null : window,
): ResolvedReportTheme {
  return runtime().getSystemTheme(viewport);
}

export function resolveReportTheme(
  preference: ReportThemePreference,
  systemTheme: ResolvedReportTheme,
): ResolvedReportTheme {
  return runtime().resolveTheme(preference, systemTheme);
}

export function applyReportTheme(
  theme: ResolvedReportTheme,
  targetDocument: Document | null = typeof document === 'undefined' ? null : document,
): void {
  runtime().applyTheme(theme, targetDocument);
}

export function watchSystemReportTheme(
  onChange: (theme: ResolvedReportTheme) => void,
  viewport: ViewportLike | null = typeof window === 'undefined' ? null : window,
): () => void {
  return runtime().watchSystemTheme(onChange, viewport);
}

export function createReportThemeController(
  options: ThemeControllerOptions = {},
): ReportThemeController {
  return runtime().createReportThemeController(options);
}

export function applyStoredReportTheme(options: ThemeControllerOptions = {}): {
  preference: ReportThemePreference;
  theme: ResolvedReportTheme;
} {
  return runtime().applyStoredReportTheme(options);
}

export function initReportTheme(options: ThemeControllerOptions = {}): ReportThemeController {
  return runtime().initReportTheme(options);
}

export function disposeReportTheme(): void {
  runtime().disposeReportTheme();
}
