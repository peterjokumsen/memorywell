import { Injectable, computed, signal } from '@angular/core';
import type { ChildChronicle, Household } from '@memorywell/ts-lib-domain';

export type ThemeMode = 'light' | 'dark';

const THEME_STORAGE_KEY = 'mw-theme';
const DARK_COLOR_SCHEME_QUERY = '(prefers-color-scheme: dark)';

function getStoredTheme(): ThemeMode | null {
  if (typeof localStorage === 'undefined') {
    return null;
  }
  try {
    const stored = localStorage.getItem(THEME_STORAGE_KEY);
    return stored === 'light' || stored === 'dark' ? stored : null;
  } catch {
    return null;
  }
}

function getSystemTheme(): ThemeMode {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') {
    return 'light';
  }
  return window.matchMedia(DARK_COLOR_SCHEME_QUERY).matches ? 'dark' : 'light';
}

function getSystemThemeQuery(): MediaQueryList | null {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') {
    return null;
  }
  return window.matchMedia(DARK_COLOR_SCHEME_QUERY);
}

@Injectable({ providedIn: 'root' })
export class SessionContextService {
  private readonly _households = signal<Household[]>([]);
  private readonly _activeHouseholdId = signal<string | null>(null);
  private readonly _chronicles = signal<ChildChronicle[]>([]);
  private readonly _activeChronicleId = signal<string | null>(null);
  private readonly _theme = signal<ThemeMode>(getStoredTheme() ?? getSystemTheme());
  private readonly systemThemeQuery = getSystemThemeQuery();

  readonly households = this._households.asReadonly();
  readonly activeHouseholdId = this._activeHouseholdId.asReadonly();
  readonly chronicles = this._chronicles.asReadonly();
  readonly activeChronicleId = this._activeChronicleId.asReadonly();
  readonly theme = this._theme.asReadonly();

  readonly activeHousehold = computed(
    () => this._households().find((h) => h.id === this._activeHouseholdId()) ?? null,
  );

  readonly activeChronicle = computed(
    () => this._chronicles().find((c) => c.id === this._activeChronicleId()) ?? null,
  );

  constructor() {
    this.applyTheme(this._theme());
    this.systemThemeQuery?.addEventListener('change', (event) => {
      if (getStoredTheme()) {
        return;
      }
      this.updateTheme(event.matches ? 'dark' : 'light');
    });
  }

  setHouseholds(households: Household[]): void {
    this._households.set(households);
    const activeId = this._activeHouseholdId();
    if (!activeId || !households.some((household) => household.id === activeId)) {
      this.selectHousehold(households[0]?.id ?? null);
    }
  }

  selectHousehold(householdId: string | null): void {
    if (this._activeHouseholdId() !== householdId) {
      this._chronicles.set([]);
      this._activeChronicleId.set(null);
    }
    this._activeHouseholdId.set(householdId);
  }

  setChronicles(chronicles: ChildChronicle[]): void {
    this._chronicles.set(chronicles);
    const activeId = this._activeChronicleId();
    if (!activeId || !chronicles.some((chronicle) => chronicle.id === activeId)) {
      this._activeChronicleId.set(chronicles[0]?.id ?? null);
    }
  }

  selectChronicle(chronicleId: string | null): void {
    this._activeChronicleId.set(chronicleId);
  }

  clear(): void {
    this._households.set([]);
    this._activeHouseholdId.set(null);
    this._chronicles.set([]);
    this._activeChronicleId.set(null);
  }

  toggleTheme(): void {
    const next = this._theme() === 'dark' ? 'light' : 'dark';
    this.persistTheme(next);
    this.updateTheme(next);
  }

  private updateTheme(theme: ThemeMode): void {
    this._theme.set(theme);
    this.applyTheme(theme);
  }

  private applyTheme(theme: ThemeMode): void {
    if (typeof document !== 'undefined') {
      document.documentElement.dataset['theme'] = theme;
    }
  }

  private persistTheme(theme: ThemeMode): void {
    if (typeof localStorage === 'undefined') {
      return;
    }
    try {
      localStorage.setItem(THEME_STORAGE_KEY, theme);
    } catch {
      /* storage unavailable */
    }
  }
}
