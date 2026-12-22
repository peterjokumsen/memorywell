import { describe, expect, it, vi } from 'vitest';
import {
  REPORT_THEME_ATTRIBUTE,
  REPORT_THEME_STORAGE_KEY,
  applyReportTheme,
  getSystemReportTheme,
  persistReportTheme,
  readStoredReportTheme,
  resolveReportTheme,
  watchSystemReportTheme,
  type ReportThemePreference,
} from './report-theme';

function fakeStorage(initial: string | null = null) {
  const values = new Map<string, string>();
  if (initial !== null) values.set(REPORT_THEME_STORAGE_KEY, initial);
  return {
    values,
    getItem: vi.fn((key: string) => values.get(key) ?? null),
    setItem: vi.fn((key: string, value: string) => {
      values.set(key, value);
    }),
  };
}

describe('report theme', () => {
  it('honors the OS theme initially and resolves explicit preferences independently', () => {
    expect(getSystemReportTheme({ matchMedia: vi.fn(() => ({ matches: true })) })).toBe('dark');
    expect(getSystemReportTheme({ matchMedia: vi.fn(() => ({ matches: false })) })).toBe('light');
    expect(getSystemReportTheme(null)).toBe('light');
    expect(resolveReportTheme('system', 'dark')).toBe('dark');
    expect(resolveReportTheme('system', 'light')).toBe('light');
    expect(resolveReportTheme('light', 'dark')).toBe('light');
    expect(resolveReportTheme('dark', 'light')).toBe('dark');
  });

  it('reads and persists report-local preferences while tolerating invalid or unavailable storage', () => {
    expect(readStoredReportTheme(fakeStorage())).toBe('system');
    expect(readStoredReportTheme(fakeStorage('dark'))).toBe('dark');
    expect(readStoredReportTheme(fakeStorage('sepia'))).toBe('system');
    expect(readStoredReportTheme(null)).toBe('system');

    const storage = fakeStorage();
    expect(persistReportTheme('light', storage)).toBe(true);
    expect(storage.setItem).toHaveBeenCalledWith(REPORT_THEME_STORAGE_KEY, 'light');
    expect(readStoredReportTheme(storage)).toBe('light');
    expect(persistReportTheme('dark', null)).toBe(false);

    const throwing = {
      getItem: vi.fn(() => {
        throw new Error('blocked');
      }),
      setItem: vi.fn(() => {
        throw new Error('blocked');
      }),
    };
    expect(readStoredReportTheme(throwing)).toBe('system');
    expect(persistReportTheme('dark', throwing)).toBe(false);
  });

  it('applies the resolved theme attribute and color scheme without touching other attributes', () => {
    const attributes = new Map<string, string>();
    const documentElement = {
      style: { colorScheme: '' },
      setAttribute: vi.fn((name: string, value: string) => attributes.set(name, value)),
    };
    const targetDocument = { documentElement } as unknown as Document;
    applyReportTheme('dark', targetDocument);
    expect(attributes.get(REPORT_THEME_ATTRIBUTE)).toBe('dark');
    expect(documentElement.style.colorScheme).toBe('dark');
    applyReportTheme('light', targetDocument);
    expect(attributes.get(REPORT_THEME_ATTRIBUTE)).toBe('light');
    expect(documentElement.style.colorScheme).toBe('light');
    applyReportTheme('dark', null);
  });

  it('watches OS theme changes and removes listeners, including legacy listener APIs', () => {
    const listeners: Array<(event: MediaQueryListEvent) => void> = [];
    const addEventListener = vi.fn(
      (_type: string, listener: (event: MediaQueryListEvent) => void) => {
        listeners.push(listener);
      },
    );
    const removeEventListener = vi.fn();
    const changes: ReportThemePreference[] = [];
    const stop = watchSystemReportTheme((theme) => changes.push(theme), {
      matchMedia: vi.fn(() => ({ matches: false, addEventListener, removeEventListener })),
    });
    listeners.forEach((listener) => listener({ matches: true } as MediaQueryListEvent));
    expect(changes).toEqual(['dark']);
    stop();
    expect(removeEventListener).toHaveBeenCalled();

    const addListener = vi.fn();
    const removeListener = vi.fn();
    const legacyStop = watchSystemReportTheme(vi.fn(), {
      matchMedia: vi.fn(() => ({ matches: false, addListener, removeListener })),
    });
    legacyStop();
    expect(addListener).toHaveBeenCalled();
    expect(removeListener).toHaveBeenCalled();
    watchSystemReportTheme(vi.fn(), {
      matchMedia: vi.fn(() => ({ matches: false })),
    })();
    watchSystemReportTheme(vi.fn(), null)();
  });
});
