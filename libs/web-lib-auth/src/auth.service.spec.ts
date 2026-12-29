import { afterEach, describe, expect, it, vi } from 'vitest';
import { AuthService, parseSessionResponse, type SessionResponse } from './auth.service';
import { SessionContextService } from './session-context.service';
import { createSessionResponse, sessionFetch } from './testing';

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

function deferredResponse(): {
  promise: Promise<Response>;
  resolve: (response: Response) => void;
  reject: (reason?: unknown) => void;
} {
  let resolve!: (response: Response) => void;
  let reject!: (reason?: unknown) => void;
  const promise = new Promise<Response>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

function jsonResponse(body: SessionResponse): Response {
  return new Response(JSON.stringify(body), {
    status: 200,
    headers: { 'Content-Type': 'application/json' },
  });
}

describe('AuthService', () => {
  function createService(): { auth: AuthService; session: SessionContextService } {
    const session = new SessionContextService();
    return { auth: new AuthService(session), session };
  }

  it('loads the server-authoritative session from GET /api/session', async () => {
    const { auth } = createService();
    const fetchMock = vi.fn(
      sessionFetch(
        createSessionResponse({
          role: 'Owner',
          householdId: 'household-1',
          contributorId: 'contributor-1',
        }),
      ),
    );

    await auth.loadSession(fetchMock);

    expect(fetchMock).toHaveBeenCalledWith(
      '/api/session',
      expect.objectContaining({
        credentials: 'include',
        headers: expect.objectContaining({
          Accept: 'application/json',
          traceparent: expect.stringMatching(/^00-[0-9a-f]{32}-[0-9a-f]{16}-01$/),
        }),
      }),
    );
    expect(auth.state()).toBe('ready');
    expect(auth.isAuthenticated()).toBe(true);
    expect(auth.principal()?.userId).toBe('test-user-1');
    expect(auth.currentRole()).toBe('Owner');
    expect(auth.isOwner()).toBe(true);
    expect(auth.memberships()).toEqual([
      { householdId: 'household-1', contributorId: 'contributor-1', role: 'Owner' },
    ]);
  });

  it('does not trust role or scope claims in the signed-in identity', async () => {
    const { auth } = createService();
    const response = new Response(
      JSON.stringify({
        clientPrincipal: {
          userId: 'u1',
          userDetails: 'alice@example.com',
          userRoles: ['Owner'],
          claims: [
            { typ: 'roles', val: 'Owner' },
            { typ: 'householdId', val: 'h1' },
          ],
        },
      }),
      { status: 200 },
    );

    await auth.loadSession(vi.fn().mockResolvedValue(response));

    expect(auth.state()).toBe('error');
    expect(auth.isAuthenticated()).toBe(false);
    expect(auth.currentRole()).toBeUndefined();
    expect(auth.isOwner()).toBe(false);
  });

  it('distinguishes signed out, setup required, and unassigned sessions', async () => {
    const { auth } = createService();

    await auth.loadSession(sessionFetch(null));
    expect(auth.state()).toBe('signed_out');
    expect(auth.isAuthenticated()).toBe(false);

    await auth.loadSession(
      sessionFetch(
        createSessionResponse({ status: 'setup_required', canInitializeHousehold: true }),
      ),
    );
    expect(auth.state()).toBe('setup_required');
    expect(auth.setupRequired()).toBe(true);
    expect(auth.canInitializeHousehold()).toBe(true);
    expect(auth.currentRole()).toBeUndefined();

    await auth.loadSession(sessionFetch(createSessionResponse({ status: 'unassigned' })));
    expect(auth.state()).toBe('unassigned');
    expect(auth.unassigned()).toBe(true);
    expect(auth.memberships()).toEqual([]);
  });

  it('fails closed with a retryable error for unavailable or malformed sessions', async () => {
    const { auth } = createService();

    await auth.loadSession(sessionFetch(503));
    expect(auth.sessionError()).toBe(true);
    expect(auth.isAuthenticated()).toBe(false);
    expect(auth.errorMessage()).not.toMatch(/503/);

    await auth.loadSession(
      sessionFetch(
        new Response(JSON.stringify({ status: 'ready', user: { userId: 'u1' }, memberships: [] }), {
          status: 200,
        }),
      ),
    );
    expect(auth.sessionError()).toBe(true);

    await auth.loadSession(vi.fn().mockRejectedValue(new Error('network down')));
    expect(auth.sessionError()).toBe(true);
    expect(auth.errorMessage()).not.toContain('network down');
  });

  it('derives the role from the selected household membership and resets stale selections', async () => {
    const { auth, session } = createService();
    const multi = createSessionResponse({
      status: 'ready',
      memberships: [
        { householdId: 'h1', contributorId: 'c1', role: 'Owner' },
        { householdId: 'h2', contributorId: 'c2', role: 'Observer' },
      ],
    });

    await auth.loadSession(sessionFetch(multi));
    expect(session.activeHouseholdId()).toBe('h1');
    expect(auth.currentRole()).toBe('Owner');

    session.selectHousehold('h2');
    expect(auth.currentRole()).toBe('Observer');
    expect(auth.isOwner()).toBe(false);
  });

  it('clears household state after sign-out and failed refresh', async () => {
    const { auth, session } = createService();
    await auth.loadSession(sessionFetch(createSessionResponse({ role: 'Owner' })));
    session.setHouseholds([{ id: 'h1', name: 'Home' }]);
    expect(session.households()).toHaveLength(1);

    auth.signOut();
    expect(auth.state()).toBe('signed_out');
    expect(auth.memberships()).toEqual([]);
    expect(session.households()).toEqual([]);
    expect(session.activeHouseholdId()).toBeNull();

    await auth.loadSession(sessionFetch(createSessionResponse({ role: 'Owner' })));
    await auth.loadSession(sessionFetch(503));
    expect(auth.state()).toBe('error');
    expect(auth.memberships()).toEqual([]);
  });

  it('clears prior authority and household context immediately while refreshing', async () => {
    const { auth, session } = createService();
    await auth.loadSession(sessionFetch(createSessionResponse({ role: 'Owner' })));
    session.setHouseholds([{ id: 'h1', name: 'Home' }]);
    let resolveFetch!: (response: Response) => void;
    const pending = new Promise<Response>((resolve) => {
      resolveFetch = resolve;
    });

    const loading = auth.loadSession(vi.fn(() => pending));

    expect(auth.state()).toBe('loading');
    expect(auth.isAuthenticated()).toBe(false);
    expect(auth.principal()).toBeNull();
    expect(auth.memberships()).toEqual([]);
    expect(auth.currentRole()).toBeUndefined();
    expect(auth.isOwner()).toBe(false);
    expect(session.households()).toEqual([]);
    expect(session.activeHouseholdId()).toBeNull();

    resolveFetch(
      new Response(JSON.stringify(createSessionResponse({ role: 'Observer' })), { status: 200 }),
    );
    await loading;
    expect(auth.state()).toBe('ready');
    expect(auth.currentRole()).toBe('Observer');
    expect(session.activeHouseholdId()).toBe('h1');
  });

  it('deduplicates concurrent startup session loads and does not repeat after settling', async () => {
    const { auth } = createService();
    const pending = deferredResponse();
    const fetchMock = vi.fn(() => pending.promise);

    const first = auth.ensureSessionLoaded(fetchMock);
    const second = auth.ensureSessionLoaded(fetchMock);
    expect(fetchMock).toHaveBeenCalledTimes(1);

    pending.resolve(jsonResponse(createSessionResponse({ role: 'Owner' })));
    await Promise.all([first, second]);
    expect(auth.state()).toBe('ready');

    await auth.ensureSessionLoaded(fetchMock);
    expect(fetchMock).toHaveBeenCalledTimes(1);
  });

  it('shares an in-flight explicit refresh with startup guards', async () => {
    const { auth } = createService();
    const pending = deferredResponse();
    const fetchMock = vi.fn(() => pending.promise);

    const refresh = auth.loadSession(fetchMock);
    const guard = auth.ensureSessionLoaded(fetchMock);
    expect(fetchMock).toHaveBeenCalledTimes(1);

    pending.resolve(jsonResponse(createSessionResponse({ role: 'Observer' })));
    await Promise.all([refresh, guard]);
    expect(auth.state()).toBe('ready');
    expect(auth.currentRole()).toBe('Observer');
  });

  it('ignores stale or out-of-order refresh responses and failures', async () => {
    const { auth, session } = createService();
    const slow = deferredResponse();
    const fast = deferredResponse();
    const fetchMock = vi
      .fn()
      .mockImplementationOnce(() => slow.promise)
      .mockImplementationOnce(() => fast.promise);

    const firstLoad = auth.loadSession(fetchMock);
    const secondLoad = auth.loadSession(fetchMock);
    fast.resolve(
      jsonResponse(
        createSessionResponse({
          userId: 'user-2',
          memberships: [{ householdId: 'h2', contributorId: 'c2', role: 'Observer' }],
        }),
      ),
    );
    await secondLoad;
    expect(auth.principal()?.userId).toBe('user-2');
    expect(auth.currentRole()).toBe('Observer');
    expect(session.activeHouseholdId()).toBe('h2');

    slow.resolve(
      jsonResponse(
        createSessionResponse({
          userId: 'user-1',
          memberships: [{ householdId: 'h1', contributorId: 'c1', role: 'Owner' }],
        }),
      ),
    );
    await firstLoad;

    expect(auth.state()).toBe('ready');
    expect(auth.principal()?.userId).toBe('user-2');
    expect(auth.memberships()).toEqual([
      { householdId: 'h2', contributorId: 'c2', role: 'Observer' },
    ]);
    expect(auth.currentRole()).toBe('Observer');
    expect(auth.isOwner()).toBe(false);
    expect(session.activeHouseholdId()).toBe('h2');

    const staleFailure = deferredResponse();
    const current = deferredResponse();
    const thirdFetch = vi
      .fn()
      .mockImplementationOnce(() => staleFailure.promise)
      .mockImplementationOnce(() => current.promise);
    const staleLoad = auth.loadSession(thirdFetch);
    const currentLoad = auth.loadSession(thirdFetch);
    current.resolve(jsonResponse(createSessionResponse({ role: 'Owner', userId: 'user-3' })));
    await currentLoad;
    staleFailure.reject(new Error('stale request failed'));
    await staleLoad;

    expect(auth.state()).toBe('ready');
    expect(auth.principal()?.userId).toBe('user-3');
    expect(auth.currentRole()).toBe('Owner');
  });

  it('invalidates an in-flight refresh when signing out', async () => {
    const { auth, session } = createService();
    const pending = deferredResponse();
    const load = auth.loadSession(vi.fn(() => pending.promise));

    auth.signOut();
    expect(auth.state()).toBe('signed_out');

    pending.resolve(jsonResponse(createSessionResponse({ role: 'Owner' })));
    await load;

    expect(auth.state()).toBe('signed_out');
    expect(auth.principal()).toBeNull();
    expect(auth.memberships()).toEqual([]);
    expect(auth.currentRole()).toBeUndefined();
    expect(session.households()).toEqual([]);
    expect(session.activeHouseholdId()).toBeNull();
  });

  it('validates session payloads and rejects inconsistent authority data', () => {
    expect(parseSessionResponse(createSessionResponse({ role: 'Owner' }))).not.toBeNull();
    expect(
      parseSessionResponse({
        ...createSessionResponse({ status: 'unassigned' }),
        canInitializeHousehold: true,
      }),
    ).toBeNull();
    expect(
      parseSessionResponse({
        ...createSessionResponse({ role: 'Owner' }),
        memberships: [{ householdId: 'h1', contributorId: 'c1', role: 'Admin' }],
      }),
    ).toBeNull();
    const invalid: SessionResponse = {
      ...createSessionResponse({ status: 'unassigned' }),
      status: 'ready',
    };
    expect(parseSessionResponse(invalid)).toBeNull();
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

  it('clears chronicles when switching households or clearing state', () => {
    const ctx = new SessionContextService();
    ctx.setHouseholds([
      { id: 'h1', name: 'Family' },
      { id: 'h2', name: 'Other' },
    ]);
    ctx.setChronicles([
      { id: 'c1', name: 'Leo', age: '3', avatar: '', memoryCount: 5, lastActivity: 'Today' },
    ]);
    ctx.selectHousehold('h2');
    expect(ctx.chronicles()).toEqual([]);
    expect(ctx.activeChronicleId()).toBeNull();

    ctx.setChronicles([
      { id: 'c2', name: 'Mila', age: '1', avatar: '', memoryCount: 1, lastActivity: 'Today' },
    ]);
    ctx.clear();
    expect(ctx.households()).toEqual([]);
    expect(ctx.chronicles()).toEqual([]);
    expect(ctx.activeHouseholdId()).toBeNull();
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
