/*
 * Canonical MemoryWell screenshot report theme runtime.
 *
 * Shared by the Angular screenshot report and the generated static landing
 * page. Keep this file dependency-free and compatible with classic browser
 * script loading so it can run before first paint.
 */
(function (root) {
  'use strict';

  const PREFERENCES = ['system', 'light', 'dark'];
  const STORAGE_KEY = 'mw-screenshot-report-theme';
  const ATTRIBUTE = 'data-report-theme';
  const DARK_QUERY = '(prefers-color-scheme: dark)';
  const OPTION_SELECTOR = '[data-report-theme-option]';
  const noop = () => undefined;

  const isPreference = (value) => typeof value === 'string' && PREFERENCES.indexOf(value) !== -1;

  const defaultStorage = () => {
    try {
      if (typeof localStorage === 'undefined') return null;
      return localStorage;
    } catch {
      return null;
    }
  };

  const defaultViewport = () => (typeof window === 'undefined' ? null : window);
  const defaultDocument = () => (typeof document === 'undefined' ? null : document);
  const defaultEventTarget = () => (typeof window === 'undefined' ? null : window);

  const readStoredPreference = (storage) => {
    const target = storage === undefined ? defaultStorage() : storage;
    if (!target) return 'system';
    try {
      const stored = target.getItem(STORAGE_KEY);
      return isPreference(stored) ? stored : 'system';
    } catch {
      return 'system';
    }
  };

  const persistPreference = (preference, storage) => {
    if (!isPreference(preference)) return false;
    const target = storage === undefined ? defaultStorage() : storage;
    if (!target) return false;
    try {
      target.setItem(STORAGE_KEY, preference);
      return true;
    } catch {
      return false;
    }
  };

  const getSystemTheme = (viewport) => {
    const target = viewport === undefined ? defaultViewport() : viewport;
    if (!target || typeof target.matchMedia !== 'function') return 'light';
    try {
      return target.matchMedia(DARK_QUERY).matches ? 'dark' : 'light';
    } catch {
      return 'light';
    }
  };

  const resolveTheme = (preference, systemTheme) =>
    preference === 'system' ? systemTheme : preference;

  const applyTheme = (theme, targetDocument) => {
    const target = targetDocument === undefined ? defaultDocument() : targetDocument;
    if (!target || !target.documentElement) return;
    target.documentElement.setAttribute(ATTRIBUTE, theme);
    if (target.documentElement.style) target.documentElement.style.colorScheme = theme;
  };

  const watchSystemTheme = (onChange, viewport) => {
    const target = viewport === undefined ? defaultViewport() : viewport;
    if (!target || typeof target.matchMedia !== 'function') return noop;
    let query;
    try {
      query = target.matchMedia(DARK_QUERY);
    } catch {
      return noop;
    }
    const listener = (event) => onChange(event.matches ? 'dark' : 'light');
    if (typeof query.addEventListener === 'function') {
      query.addEventListener('change', listener);
      return () => {
        if (typeof query.removeEventListener === 'function') {
          query.removeEventListener('change', listener);
        }
      };
    }
    if (typeof query.addListener === 'function') {
      query.addListener(listener);
      return () => {
        if (typeof query.removeListener === 'function') query.removeListener(listener);
      };
    }
    return noop;
  };

  const applyStoredReportTheme = (options) => {
    const opts = options || {};
    const storage = opts.storage === undefined ? defaultStorage() : opts.storage;
    const viewport = opts.viewport === undefined ? defaultViewport() : opts.viewport;
    const targetDocument = opts.document === undefined ? defaultDocument() : opts.document;
    const preference = readStoredPreference(storage);
    const theme = resolveTheme(preference, getSystemTheme(viewport));
    applyTheme(theme, targetDocument);
    return { preference, theme };
  };

  const createReportThemeController = (options) => {
    const opts = options || {};
    const storage = opts.storage === undefined ? defaultStorage() : opts.storage;
    const viewport = opts.viewport === undefined ? defaultViewport() : opts.viewport;
    const targetDocument = opts.document === undefined ? defaultDocument() : opts.document;
    const eventTarget = opts.eventTarget === undefined ? defaultEventTarget() : opts.eventTarget;

    let preference = readStoredPreference(storage);
    let systemTheme = getSystemTheme(viewport);
    let resolvedTheme = resolveTheme(preference, systemTheme);
    const listeners = [];

    const notify = () => {
      listeners.forEach((listener) => {
        try {
          listener(resolvedTheme, preference);
        } catch {
          // A listener failure must not break theme synchronization.
        }
      });
    };

    const apply = () => {
      resolvedTheme = resolveTheme(preference, systemTheme);
      applyTheme(resolvedTheme, targetDocument);
      notify();
    };

    const setPreference = (next) => {
      if (!isPreference(next)) return false;
      preference = next;
      persistPreference(preference, storage);
      apply();
      return true;
    };

    const refresh = () => {
      const stored = readStoredPreference(storage);
      if (stored !== preference) preference = stored;
      systemTheme = getSystemTheme(viewport);
      apply();
    };

    const stopWatch = watchSystemTheme((theme) => {
      systemTheme = theme;
      if (preference === 'system') apply();
    }, viewport);

    const onStorage = (event) => {
      if (event && event.key !== null && event.key !== STORAGE_KEY) return;
      const stored = readStoredPreference(storage);
      if (stored !== preference) {
        preference = stored;
        apply();
      }
    };

    const onPageShow = () => refresh();

    if (eventTarget && typeof eventTarget.addEventListener === 'function') {
      eventTarget.addEventListener('storage', onStorage);
      eventTarget.addEventListener('pageshow', onPageShow);
    }

    apply();

    return {
      getPreference: () => preference,
      getResolvedTheme: () => resolvedTheme,
      setPreference,
      refresh,
      subscribe: (listener) => {
        listeners.push(listener);
        return () => {
          const index = listeners.indexOf(listener);
          if (index !== -1) listeners.splice(index, 1);
        };
      },
      dispose: () => {
        stopWatch();
        if (eventTarget && typeof eventTarget.removeEventListener === 'function') {
          eventTarget.removeEventListener('storage', onStorage);
          eventTarget.removeEventListener('pageshow', onPageShow);
        }
        listeners.length = 0;
      },
    };
  };

  let activeController = null;
  let activeCleanup = null;

  const syncOptionButtons = (targetDocument, controller) => {
    const target = targetDocument || defaultDocument();
    if (!target || typeof target.querySelectorAll !== 'function') return;
    const current = controller.getPreference();
    Array.from(target.querySelectorAll(OPTION_SELECTOR)).forEach((option) => {
      const active = option.getAttribute('data-report-theme-option') === current;
      option.setAttribute('aria-pressed', active ? 'true' : 'false');
      if (option.classList) option.classList.toggle('is-active', active);
    });
  };

  const bindOptionButtons = (targetDocument, controller) => {
    const target = targetDocument || defaultDocument();
    if (!target || typeof target.querySelectorAll !== 'function') return noop;
    const handlers = Array.from(target.querySelectorAll(OPTION_SELECTOR)).map((option) => {
      const handler = () =>
        controller.setPreference(option.getAttribute('data-report-theme-option'));
      option.addEventListener('click', handler);
      return [option, handler];
    });
    return () => {
      handlers.forEach(([option, handler]) => option.removeEventListener('click', handler));
    };
  };

  const disposeReportTheme = () => {
    if (activeController) activeController.dispose();
    if (activeCleanup) activeCleanup();
    activeController = null;
    activeCleanup = null;
  };

  const initReportTheme = (options) => {
    const opts = options || {};
    disposeReportTheme();
    const controller = createReportThemeController(opts);
    const targetDocument = opts.document === undefined ? defaultDocument() : opts.document;
    const unsubscribe = controller.subscribe(() => syncOptionButtons(targetDocument, controller));
    let cleanupButtons = noop;
    const bind = () => {
      cleanupButtons();
      cleanupButtons = bindOptionButtons(targetDocument, controller);
      syncOptionButtons(targetDocument, controller);
    };
    const onReady = () => bind();
    const target = targetDocument;
    bind();
    if (
      target &&
      target.readyState === 'loading' &&
      typeof target.addEventListener === 'function'
    ) {
      target.addEventListener('DOMContentLoaded', onReady, { once: true });
    }
    activeController = controller;
    activeCleanup = () => {
      unsubscribe();
      cleanupButtons();
      if (target && typeof target.removeEventListener === 'function') {
        target.removeEventListener('DOMContentLoaded', onReady);
      }
    };
    return controller;
  };

  const api = {
    PREFERENCES,
    STORAGE_KEY,
    ATTRIBUTE,
    isPreference,
    readStoredPreference,
    persistPreference,
    getSystemTheme,
    resolveTheme,
    applyTheme,
    watchSystemTheme,
    applyStoredReportTheme,
    createReportThemeController,
    initReportTheme,
    disposeReportTheme,
    getActiveController: () => activeController,
  };

  if (root) root.MemoryWellReportTheme = api;
  if (typeof module !== 'undefined' && module.exports) module.exports = api;
})(typeof globalThis !== 'undefined' ? globalThis : this);
