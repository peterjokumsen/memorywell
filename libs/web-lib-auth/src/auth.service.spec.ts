import { afterEach, describe, expect, it, vi } from 'vitest';
import { AuthService, deriveRole } from './auth.service';
import { SessionContextService } from './session-context.service';

interface ThemeEnvironment {
  storage: Storage;
  documentElement: { dataset: Record<string, string> };
  setSystemDark(matches: boolean): void;
}

function setupThemeEnvironment(
  options: { systemDark?: boolean; savedTheme?: string | null } = {},
): ThemeEnvironment {
  const values = new Map<string, string>();
  if (options.savedTheme != null) {
    values.set('mw-theme', options.savedTheme);
  }
  const storage = {
    getItem: vi.fn((key: string) => values.get(key) ?? null),
    setItem: vi.fn((key: string, value: string) => {
      values.set(key, value);
    }),
    removeItem: vi.fn((key: string) => {
      values.delete(key);
    }),
    clear: vi.fn(() => values.clear()),
    key: vi.fn(),
    get length() {
      return values.size;
    },
  } as unknown as Storage;
  const listeners: Array<(event: MediaQueryListEvent) => void> = [];
  const query = {
    matches: options.systemDark ?? false,
    media: '(prefers-color-scheme: dark)',
    addEventListener: (_type: string, listener: EventListenerOrEventListenerObject) => {
      if (typeof listener === 'function') {
        listeners.push(listener as (event: MediaQueryListEvent) => void);
      }
    },
    removeEventListener: vi.fn(),
  };
  const documentElement = { dataset: {} as Record<string, string> };
  vi.stubGlobal('localStorage', storage);
  vi.stubGlobal('document', { documentElement });
  vi.stubGlobal('window', { matchMedia: vi.fn(() => query) });

  return {
    storage,
    documentElement,
    setSystemDark(matches: boolean) {
      query.matches = matches;
      for (const listener of listeners) {
        listener({ matches } as MediaQueryListEvent);
      }
    },
  };
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('AuthService', () => {
  it('loads principal from /.auth/me', async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValue(
        new Response(
          JSON.stringify({ clientPrincipal: { userId: 'u1', userDetails: 'alice@example.com' } }),
          { status: 200 },
        ),
      );

    const service = new AuthService();
    await service.loadSession(fetchMock);

    expect(service.isAuthenticated()).toBe(true);
    expect(service.principal()?.userDetails).toBe('alice@example.com');
    expect(service.loading()).toBe(false);
  });

  it('supports dev identity override', () => {
    const service = new AuthService();
    service.setDevIdentity('dev-1', 'Dev Parent', 'Owner');
    expect(service.isAuthenticated()).toBe(true);
    expect(service.currentRole()).toBe('Owner');
  });

  it('does not default an unauthenticated session to Owner', () => {
    const service = new AuthService();
    expect(service.isAuthenticated()).toBe(false);
    expect(service.currentRole()).toBeUndefined();
    expect(service.isOwner()).toBe(false);
  });

  it('maps Easy Auth roles and claims to a domain role', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(
        JSON.stringify({
          clientPrincipal: {
            userId: 'u2',
            userDetails: 'bob@example.com',
            userRoles: ['authenticated'],
            claims: [{ typ: 'roles', val: 'Full Contributor' }],
          },
        }),
        { status: 200 },
      ),
    );

    const service = new AuthService();
    await service.loadSession(fetchMock);

    expect(service.currentRole()).toBe('Full Contributor');
    expect(service.isOwner()).toBe(false);
  });

  it('derives the highest privilege role from multiple role claims', () => {
    expect(deriveRole(['authenticated', 'Observer', 'Owner'])).toBe('Owner');
    expect(deriveRole(['unknown'])).toBeUndefined();
    expect(deriveRole([])).toBeUndefined();
  });

  it('derives owner state from the current role', () => {
    const service = new AuthService();
    service.setCurrentRole('Owner');
    expect(service.isOwner()).toBe(true);

    service.setCurrentRole('Observer');
    expect(service.isOwner()).toBe(false);
  });
});

describe('SessionContextService', () => {
  it('auto-selects first household and chronicle', () => {
    const ctx = new SessionContextService();
    ctx.setHouseholds([{ id: 'h1', name: 'Family' }]);
    ctx.setChronicles([
      { id: 'c1', name: 'Leo', age: '3', avatar: '', memoryCount: 5, lastActivity: 'Today' },
    ]);

    expect(ctx.activeHousehold()?.id).toBe('h1');
    expect(ctx.activeChronicle()?.id).toBe('c1');
  });

  it('defaults to the OS dark preference and applies theme on startup', () => {
    const env = setupThemeEnvironment({ systemDark: true });

    const ctx = new SessionContextService();

    expect(ctx.theme()).toBe('dark');
    expect(env.documentElement.dataset['theme']).toBe('dark');
    expect(env.storage.setItem).not.toHaveBeenCalled();
  });

  it('defaults to light when the OS prefers light', () => {
    const env = setupThemeEnvironment({ systemDark: false });

    const ctx = new SessionContextService();

    expect(ctx.theme()).toBe('light');
    expect(env.documentElement.dataset['theme']).toBe('light');
  });

  it('uses a saved theme preference instead of the OS default', () => {
    const env = setupThemeEnvironment({ systemDark: false, savedTheme: 'dark' });

    const ctx = new SessionContextService();

    expect(ctx.theme()).toBe('dark');
    expect(env.documentElement.dataset['theme']).toBe('dark');
  });

  it('ignores an invalid saved theme and falls back to the OS preference', () => {
    const env = setupThemeEnvironment({ systemDark: true, savedTheme: 'sepia' });

    const ctx = new SessionContextService();

    expect(ctx.theme()).toBe('dark');
    expect(env.documentElement.dataset['theme']).toBe('dark');
  });

  it('toggles, applies, and persists the explicit theme across reloads', () => {
    const env = setupThemeEnvironment({ systemDark: false });
    const ctx = new SessionContextService();

    ctx.toggleTheme();

    expect(ctx.theme()).toBe('dark');
    expect(env.documentElement.dataset['theme']).toBe('dark');
    expect(env.storage.setItem).toHaveBeenCalledWith('mw-theme', 'dark');

    const reloaded = new SessionContextService();
    expect(reloaded.theme()).toBe('dark');
    expect(env.documentElement.dataset['theme']).toBe('dark');
  });

  it('follows OS theme changes while no saved preference exists', () => {
    const env = setupThemeEnvironment({ systemDark: false });
    const ctx = new SessionContextService();

    env.setSystemDark(true);
    expect(ctx.theme()).toBe('dark');
    expect(env.documentElement.dataset['theme']).toBe('dark');

    env.setSystemDark(false);
    expect(ctx.theme()).toBe('light');
    expect(env.documentElement.dataset['theme']).toBe('light');
  });

  it('does not override an explicit preference when the OS theme changes', () => {
    const env = setupThemeEnvironment({ systemDark: true });
    const ctx = new SessionContextService();

    ctx.toggleTheme();
    expect(ctx.theme()).toBe('light');

    env.setSystemDark(false);
    env.setSystemDark(true);

    expect(ctx.theme()).toBe('light');
    expect(env.documentElement.dataset['theme']).toBe('light');
  });
});
