import { describe, expect, it, vi } from 'vitest';
import {
  REPORT_THEME_ATTRIBUTE,
  REPORT_THEME_STORAGE_KEY,
  applyReportTheme,
  applyStoredReportTheme,
  createReportThemeController,
  disposeReportTheme,
  getSystemReportTheme,
  initReportTheme,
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

function fakeViewport(initialDark = false) {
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
  return {
    viewport: { matchMedia: vi.fn(() => query) },
    query,
    listeners,
    setDark(value: boolean) {
      dark = value;
      listeners.forEach((listener) => listener({ matches: value } as MediaQueryListEvent));
    },
  };
}

function fakeEventTarget() {
  const listeners = new Map<string, Set<(event: Event) => void>>();
  return {
    target: {
      addEventListener: vi.fn((type: string, listener: (event: Event) => void) => {
        const set = listeners.get(type) ?? new Set();
        set.add(listener);
        listeners.set(type, set);
      }),
      removeEventListener: vi.fn((type: string, listener: (event: Event) => void) => {
        listeners.get(type)?.delete(listener);
      }),
    },
    listeners,
    dispatch(type: string, event: Event) {
      listeners.get(type)?.forEach((listener) => listener(event));
    },
  };
}

function fakeDocument() {
  const attributes = new Map<string, string>();
  return {
    documentElement: {
      style: { colorScheme: '' },
      setAttribute: vi.fn((name: string, value: string) => attributes.set(name, value)),
    },
    attributes,
  } as unknown as Document & { attributes: Map<string, string> };
}

describe('report theme controller runtime', () => {
  it('shares explicit and system preferences, persists them and follows OS changes only in System mode', () => {
    const { viewport, setDark } = fakeViewport(true);
    const storage = fakeStorage();
    const controller = createReportThemeController({ storage, viewport, document: fakeDocument() });
    expect(controller.getPreference()).toBe('system');
    expect(controller.getResolvedTheme()).toBe('dark');

    setDark(false);
    expect(controller.getResolvedTheme()).toBe('light');

    expect(controller.setPreference('light')).toBe(true);
    expect(storage.values.get(REPORT_THEME_STORAGE_KEY)).toBe('light');
    setDark(true);
    expect(controller.getResolvedTheme()).toBe('light');

    expect(controller.setPreference('dark')).toBe(true);
    setDark(false);
    expect(controller.getResolvedTheme()).toBe('dark');

    expect(controller.setPreference('invalid' as never)).toBe(false);
    expect(controller.getPreference()).toBe('dark');
    controller.dispose();
  });

  it('synchronizes same-origin storage changes and refreshes on BFCache restore, then cleans up', () => {
    const { viewport, setDark, query } = fakeViewport(false);
    const storage = fakeStorage('light');
    const events = fakeEventTarget();
    const documentRef = fakeDocument();
    const controller = createReportThemeController({
      storage,
      viewport,
      document: documentRef,
      eventTarget: events.target as unknown as Pick<
        Window,
        'addEventListener' | 'removeEventListener'
      >,
    });
    expect(controller.getPreference()).toBe('light');
    expect(documentRef.attributes.get(REPORT_THEME_ATTRIBUTE)).toBe('light');

    storage.values.set(REPORT_THEME_STORAGE_KEY, 'dark');
    events.dispatch('storage', { key: REPORT_THEME_STORAGE_KEY } as StorageEvent);
    expect(controller.getPreference()).toBe('dark');
    expect(controller.getResolvedTheme()).toBe('dark');
    expect(documentRef.attributes.get(REPORT_THEME_ATTRIBUTE)).toBe('dark');

    storage.values.set(REPORT_THEME_STORAGE_KEY, 'light');
    events.dispatch('storage', { key: 'other-key' } as StorageEvent);
    expect(controller.getPreference()).toBe('dark');

    storage.values.set(REPORT_THEME_STORAGE_KEY, 'system');
    setDark(true);
    storage.values.set(REPORT_THEME_STORAGE_KEY, 'invalid');
    events.dispatch('pageshow', new Event('pageshow'));
    expect(controller.getPreference()).toBe('system');
    expect(controller.getResolvedTheme()).toBe('dark');
    expect(documentRef.attributes.get(REPORT_THEME_ATTRIBUTE)).toBe('dark');

    const seen: string[] = [];
    controller.subscribe((theme) => seen.push(theme));
    setDark(false);
    expect(seen).toEqual(['light']);
    controller.dispose();
    expect(query.removeEventListener).toHaveBeenCalled();
    expect(events.target.removeEventListener).toHaveBeenCalled();
    setDark(true);
    expect(controller.getResolvedTheme()).toBe('light');
  });

  it('applies stored preferences without side effects and tolerates unavailable storage', () => {
    const { viewport } = fakeViewport(true);
    const documentRef = fakeDocument();
    expect(
      applyStoredReportTheme({
        storage: fakeStorage('light'),
        viewport,
        document: documentRef,
      }),
    ).toEqual({ preference: 'light', theme: 'light' });
    expect(documentRef.attributes.get(REPORT_THEME_ATTRIBUTE)).toBe('light');

    const fallbackDocument = fakeDocument();
    expect(applyStoredReportTheme({ storage: null, viewport, document: fallbackDocument })).toEqual(
      { preference: 'system', theme: 'dark' },
    );
    expect(fallbackDocument.attributes.get(REPORT_THEME_ATTRIBUTE)).toBe('dark');
  });

  it('binds landing-page theme option buttons and removes handlers on dispose', () => {
    const { viewport, setDark } = fakeViewport(false);
    const storage = fakeStorage('system');
    const events = fakeEventTarget();
    const documentRef = document.implementation.createHTMLDocument('theme test');
    const fieldset = documentRef.createElement('fieldset');
    for (const preference of ['system', 'light', 'dark']) {
      const button = documentRef.createElement('button');
      button.setAttribute('data-report-theme-option', preference);
      fieldset.appendChild(button);
    }
    documentRef.body.appendChild(fieldset);
    const buttons = Array.from(fieldset.querySelectorAll<HTMLButtonElement>('button'));

    const controller = initReportTheme({
      storage,
      viewport,
      document: documentRef,
      eventTarget: events.target as unknown as Pick<
        Window,
        'addEventListener' | 'removeEventListener'
      >,
    });
    expect(buttons.map((button) => button.getAttribute('aria-pressed'))).toEqual([
      'true',
      'false',
      'false',
    ]);
    expect(documentRef.documentElement.getAttribute(REPORT_THEME_ATTRIBUTE)).toBe('light');

    buttons[2].click();
    expect(controller.getPreference()).toBe('dark');
    expect(storage.values.get(REPORT_THEME_STORAGE_KEY)).toBe('dark');
    expect(buttons.map((button) => button.getAttribute('aria-pressed'))).toEqual([
      'false',
      'false',
      'true',
    ]);
    expect(documentRef.documentElement.getAttribute(REPORT_THEME_ATTRIBUTE)).toBe('dark');

    buttons[0].click();
    expect(controller.getPreference()).toBe('system');
    setDark(true);
    expect(documentRef.documentElement.getAttribute(REPORT_THEME_ATTRIBUTE)).toBe('dark');
    expect(buttons[0].getAttribute('aria-pressed')).toBe('true');

    disposeReportTheme();
    buttons[1].click();
    expect(controller.getPreference()).toBe('system');
    expect(storage.values.get(REPORT_THEME_STORAGE_KEY)).toBe('system');
  });
});
