import { TestBed } from '@angular/core/testing';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { REPORT_THEME_ATTRIBUTE, REPORT_THEME_STORAGE_KEY } from './report-theme';
import { ReportThemeService } from './report-theme.service';

function installLocalStorage(): Storage {
  const values = new Map<string, string>();
  const storage = {
    getItem: vi.fn((key: string) => values.get(key) ?? null),
    setItem: vi.fn((key: string, value: string) => values.set(key, value)),
    removeItem: vi.fn((key: string) => values.delete(key)),
    clear: vi.fn(() => values.clear()),
    key: vi.fn(),
    get length() {
      return values.size;
    },
  } as unknown as Storage;
  vi.stubGlobal('localStorage', storage);
  return storage;
}

function installMatchMedia(initialDark: boolean) {
  let dark = initialDark;
  const listeners = new Set<(event: MediaQueryListEvent) => void>();
  const query = {
    get matches() {
      return dark;
    },
    addEventListener: vi.fn((_type: string, listener: (event: MediaQueryListEvent) => void) => {
      listeners.add(listener);
    }),
    removeEventListener: vi.fn((_type: string, listener: (event: MediaQueryListEvent) => void) => {
      listeners.delete(listener);
    }),
  };
  vi.stubGlobal(
    'matchMedia',
    vi.fn(() => query),
  );
  return {
    query,
    setDark(value: boolean) {
      dark = value;
      listeners.forEach((listener) => listener({ matches: value } as MediaQueryListEvent));
    },
  };
}

function createService(): ReportThemeService {
  TestBed.configureTestingModule({ providers: [ReportThemeService] });
  return TestBed.inject(ReportThemeService);
}

beforeEach(() => {
  installLocalStorage();
});

afterEach(() => {
  TestBed.resetTestingModule();
  localStorage.removeItem(REPORT_THEME_STORAGE_KEY);
  vi.unstubAllGlobals();
  document.documentElement.removeAttribute(REPORT_THEME_ATTRIBUTE);
  document.documentElement.style.colorScheme = '';
});

describe('ReportThemeService', () => {
  it('initializes from OS preference and persists explicit selections shared with the landing page', () => {
    const media = installMatchMedia(true);
    localStorage.setItem(REPORT_THEME_STORAGE_KEY, 'system');
    const service = createService();
    expect(service.preference()).toBe('system');
    expect(service.resolvedTheme()).toBe('dark');
    expect(document.documentElement.getAttribute(REPORT_THEME_ATTRIBUTE)).toBe('dark');

    media.setDark(false);
    expect(service.resolvedTheme()).toBe('light');
    expect(document.documentElement.getAttribute(REPORT_THEME_ATTRIBUTE)).toBe('light');

    service.setPreference('dark');
    expect(service.preference()).toBe('dark');
    expect(service.resolvedTheme()).toBe('dark');
    expect(localStorage.getItem(REPORT_THEME_STORAGE_KEY)).toBe('dark');
    expect(document.documentElement.getAttribute(REPORT_THEME_ATTRIBUTE)).toBe('dark');

    media.setDark(false);
    expect(service.resolvedTheme()).toBe('dark');
    service.setPreference('light');
    expect(service.resolvedTheme()).toBe('light');
    expect(localStorage.getItem(REPORT_THEME_STORAGE_KEY)).toBe('light');
  });

  it('synchronizes storage events, BFCache refresh and rejects invalid preferences', () => {
    installMatchMedia(false);
    localStorage.setItem(REPORT_THEME_STORAGE_KEY, 'light');
    const service = createService();
    expect(service.preference()).toBe('light');

    localStorage.setItem(REPORT_THEME_STORAGE_KEY, 'dark');
    window.dispatchEvent(new StorageEvent('storage', { key: REPORT_THEME_STORAGE_KEY }));
    expect(service.preference()).toBe('dark');
    expect(document.documentElement.getAttribute(REPORT_THEME_ATTRIBUTE)).toBe('dark');

    localStorage.setItem(REPORT_THEME_STORAGE_KEY, 'system');
    window.dispatchEvent(new StorageEvent('storage', { key: 'unrelated' }));
    expect(service.preference()).toBe('dark');
    window.dispatchEvent(new Event('pageshow'));
    expect(service.preference()).toBe('system');
    expect(service.resolvedTheme()).toBe('light');

    service.setPreference('sepia' as never);
    expect(service.preference()).toBe('system');
  });

  it('disposes media-query and window listeners when destroyed', () => {
    const media = installMatchMedia(true);
    const service = createService();
    expect(service.resolvedTheme()).toBe('dark');
    TestBed.resetTestingModule();
    expect(media.query.removeEventListener).toHaveBeenCalled();
    media.setDark(false);
    expect(document.documentElement.getAttribute(REPORT_THEME_ATTRIBUTE)).toBe('dark');
  });
});
