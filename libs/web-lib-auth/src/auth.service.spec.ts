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

function encodeJwtSegment(value: unknown): string {
  return btoa(JSON.stringify(value)).replaceAll('+', '-').replaceAll('/', '_').replaceAll('=', '');
}

function fakeIdToken(claims: Record<string, unknown>): string {
  return `${encodeJwtSegment({ alg: 'RS256' })}.${encodeJwtSegment(claims)}.sig`;
}

describe('OIDC lifecycle in AuthService', () => {
  const runtimeConfig = {
    auth: {
      authority: 'https://tenant.ciamlogin.com/t/v2.0',
      clientId: 'spa-client',
      redirectUri: 'https://web.example/',
      postLogoutRedirectUri: 'https://web.example/',
      scopes: ['openid', 'profile', 'api://api-client/access_as_user'],
      resource: 'api://api-client',
    },
  };
  const discovery = {
    authorization_endpoint: 'https://tenant.ciamlogin.com/t/oauth2/v2.0/authorize',
    token_endpoint: 'https://tenant.ciamlogin.com/t/oauth2/v2.0/token',
    issuer: 'https://tenant.ciamlogin.com/t/v2.0',
    end_session_endpoint: 'https://tenant.ciamlogin.com/t/oauth2/v2.0/logout',
  };

  function stubBrowser(options: { href?: string; search?: string } = {}) {
    const values = new Map<string, string>();
    const sessionStorage = {
      getItem: vi.fn((key: string) => values.get(key) ?? null),
      setItem: vi.fn((key: string, value: string) => values.set(key, value)),
      removeItem: vi.fn((key: string) => values.delete(key)),
    };
    const location = {
      origin: 'https://web.example',
      href: options.href ?? 'https://web.example/dashboard',
      pathname: '/dashboard',
      search: options.search ?? '',
      hash: '',
      assign: vi.fn(),
    };
    const history = { replaceState: vi.fn() };
    vi.stubGlobal('window', { location, history });
    vi.stubGlobal('sessionStorage', sessionStorage);
    return { sessionStorage, location, history };
  }

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('logs in with Authorization Code + PKCE and logout uses provider end-session', async () => {
    vi.stubGlobal('__MEMORYWELL_CONFIG__', runtimeConfig);
    const { location, sessionStorage } = stubBrowser();
    const fetchMock = vi.fn(
      async () =>
        new Response(JSON.stringify(discovery), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        }),
    );
    vi.stubGlobal('fetch', fetchMock);
    const auth = new AuthService(new SessionContextService());
    expect(auth.oidcEnabled).toBe(true);
    expect(auth.signInHref).toBe('/');
    expect(auth.signOutHref).toBe('/');
    await auth.login('/dashboard');
    const target = new URL(String(location.assign.mock.calls[0]?.[0]));
    expect(target.origin + target.pathname).toBe(discovery.authorization_endpoint);
    expect(target.searchParams.get('response_type')).toBe('code');
    expect(target.searchParams.get('client_id')).toBe('spa-client');
    expect(target.searchParams.get('redirect_uri')).toBe('https://web.example/');
    expect(target.searchParams.get('code_challenge_method')).toBe('S256');
    expect(target.searchParams.get('scope')).toContain('api://api-client/access_as_user');
    const pending = JSON.parse(String(sessionStorage.setItem.mock.calls[0]?.[1])) as {
      state: string;
      codeVerifier: string;
    };
    expect(target.searchParams.get('state')).toBe(pending.state);
    expect(pending.codeVerifier.length).toBeGreaterThan(32);

    sessionStorage.setItem(
      'mw-oidc-tokens',
      JSON.stringify({ accessToken: 'token', expiresAt: Date.now() + 60000, tokenType: 'Bearer' }),
    );
    location.assign.mockClear();
    await auth.logout();
    const logout = new URL(String(location.assign.mock.calls[0]?.[0]));
    expect(logout.origin + logout.pathname).toBe(discovery.end_session_endpoint);
    expect(logout.searchParams.get('post_logout_redirect_uri')).toBe('https://web.example/');
    expect(logout.searchParams.get('client_id')).toBe('spa-client');
    expect(sessionStorage.removeItem).toHaveBeenCalledWith('mw-oidc-tokens');
    expect(auth.state()).toBe('signed_out');
  });

  it('completes the callback, calls session with bearer token and handles signed-out config', async () => {
    vi.stubGlobal('__MEMORYWELL_CONFIG__', runtimeConfig);
    const { sessionStorage, history } = stubBrowser({
      href: 'https://web.example/?code=auth-code&state=state-1',
      search: '?code=auth-code&state=state-1',
    });
    const pending = {
      state: 'state-1',
      nonce: 'nonce-1',
      codeVerifier: 'verifier-1',
      issuer: discovery.issuer,
      redirectUri: 'https://web.example/',
    };
    sessionStorage.setItem('mw-oidc-pending', JSON.stringify(pending));
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith('/.well-known/openid-configuration')) {
        return new Response(JSON.stringify(discovery), { status: 200 });
      }
      if (url === discovery.token_endpoint) {
        return new Response(
          JSON.stringify({
            access_token: 'access-token',
            id_token: fakeIdToken({
              iss: discovery.issuer,
              aud: 'spa-client',
              nonce: 'nonce-1',
              exp: Math.floor(Date.now() / 1000) + 300,
            }),
            token_type: 'Bearer',
            expires_in: 600,
          }),
          { status: 200 },
        );
      }
      if (url === '/api/session') {
        return new Response(JSON.stringify(createSessionResponse({ role: 'Owner' })), {
          status: 200,
        });
      }
      throw new Error(`unexpected ${url}`);
    });
    const auth = new AuthService(new SessionContextService());
    await auth.loadSession(fetchMock as unknown as typeof fetch);
    expect(auth.state()).toBe('ready');
    expect(history.replaceState).toHaveBeenCalledWith({}, '', '/');
    const sessionCall = fetchMock.mock.calls.find((call) => String(call[0]) === '/api/session');
    expect(sessionCall).toBeTruthy();
    expect((sessionCall?.[1] as RequestInit).headers).toMatchObject({
      Authorization: 'Bearer access-token',
    });
    expect((sessionCall?.[1] as RequestInit).credentials).toBe('omit');

    stubBrowser();
    const signedOut = new AuthService(new SessionContextService());
    const noFetch = vi.fn();
    await signedOut.loadSession(noFetch as unknown as typeof fetch);
    expect(noFetch).not.toHaveBeenCalled();
    expect(signedOut.state()).toBe('signed_out');
  });

  it('fails closed on invalid callback, discovery failure and logout errors', async () => {
    vi.stubGlobal('__MEMORYWELL_CONFIG__', runtimeConfig);
    stubBrowser({
      href: 'https://web.example/?error=access_denied',
      search: '?error=access_denied',
    });
    const auth = new AuthService(new SessionContextService());
    const fetchMock = vi.fn();
    await auth.loadSession(fetchMock as unknown as typeof fetch);
    expect(auth.state()).toBe('error');

    const loginFail = new AuthService(new SessionContextService());
    vi.stubGlobal('window', {
      location: { origin: 'https://web.example', href: 'https://web.example/', assign: vi.fn() },
      history: { replaceState: vi.fn() },
    });
    vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('offline')));
    await loginFail.login();
    expect(loginFail.state()).toBe('error');

    const logoutFail = new AuthService(new SessionContextService());
    await logoutFail.logout();
    expect(logoutFail.state()).toBe('signed_out');
  });
});

describe('Direct OIDC and API runtime configuration', () => {
  const runtimeConfig = {
    apiBaseUrl: 'https://api.example',
    auth: {
      authority: 'https://tenant.ciamlogin.com/t/v2.0',
      clientId: 'spa-client',
      redirectUri: 'https://web.example/',
      postLogoutRedirectUri: 'https://web.example/',
      scopes: ['openid', 'profile', 'api://api-client/access_as_user'],
      resource: 'api://api-client',
    },
  };
  const discovery = {
    authorization_endpoint: 'https://tenant.ciamlogin.com/t/oauth2/v2.0/authorize',
    token_endpoint: 'https://tenant.ciamlogin.com/t/oauth2/v2.0/token',
    issuer: 'https://tenant.ciamlogin.com/t/v2.0',
    end_session_endpoint: 'https://tenant.ciamlogin.com/t/oauth2/v2.0/logout',
  };

  function stubBrowser(options: { href?: string; search?: string } = {}) {
    const values = new Map<string, string>();
    const sessionStorage = {
      getItem: vi.fn((key: string) => values.get(key) ?? null),
      setItem: vi.fn((key: string, value: string) => values.set(key, value)),
      removeItem: vi.fn((key: string) => values.delete(key)),
    };
    const location = {
      origin: 'https://web.example',
      href: options.href ?? 'https://web.example/dashboard',
      pathname: '/dashboard',
      search: options.search ?? '',
      hash: '',
      assign: vi.fn(),
    };
    const history = { replaceState: vi.fn() };
    vi.stubGlobal('window', { location, history });
    vi.stubGlobal('sessionStorage', sessionStorage);
    return { sessionStorage, location, history };
  }

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('logs in via Authorization Code + PKCE and preserves a safe return path', async () => {
    vi.stubGlobal('__MEMORYWELL_CONFIG__', runtimeConfig);
    const { location, sessionStorage } = stubBrowser();
    const fetchMock = vi.fn(
      async () =>
        new Response(JSON.stringify(discovery), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        }),
    );
    vi.stubGlobal('fetch', fetchMock);
    const auth = new AuthService(new SessionContextService());
    expect(auth.signInHref).toBe('/');
    expect(auth.signOutHref).toBe('/');
    await auth.login('/invite?code=keep');
    expect(fetchMock).toHaveBeenCalledWith(
      discovery.issuer + '/.well-known/openid-configuration',
      expect.anything(),
    );
    const target = new URL(String(location.assign.mock.calls[0]?.[0]));
    expect(target.origin + target.pathname).toBe(discovery.authorization_endpoint);
    expect(target.searchParams.get('response_type')).toBe('code');
    expect(target.searchParams.get('client_id')).toBe('spa-client');
    expect(target.searchParams.get('redirect_uri')).toBe('https://web.example/');
    expect(target.searchParams.get('code_challenge_method')).toBe('S256');
    expect(target.searchParams.get('scope')).toContain('api://api-client/access_as_user');
    const pending = JSON.parse(String(sessionStorage.setItem.mock.calls[0]?.[1])) as {
      state: string;
      returnTo: string;
    };
    expect(target.searchParams.get('state')).toBe(pending.state);
    expect(pending.returnTo).toBe('/invite?code=keep');
  });

  it('handles the OIDC callback and calls the configured direct API with a bearer token', async () => {
    vi.stubGlobal('__MEMORYWELL_CONFIG__', runtimeConfig);
    const { location, history, sessionStorage } = stubBrowser({
      href: 'https://web.example/?code=auth-code&state=state-1',
      search: '?code=auth-code&state=state-1',
    });
    const pending = {
      state: 'state-1',
      nonce: 'nonce-1',
      codeVerifier: 'verifier-1',
      issuer: discovery.issuer,
      redirectUri: 'https://web.example/',
      returnTo: '/dashboard',
    };
    sessionStorage.setItem('mw-oidc-pending', JSON.stringify(pending));
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith('/.well-known/openid-configuration')) {
        return new Response(JSON.stringify(discovery), { status: 200 });
      }
      if (url === discovery.token_endpoint) {
        return new Response(
          JSON.stringify({
            access_token: 'access-token',
            id_token: fakeIdToken({
              iss: discovery.issuer,
              aud: 'spa-client',
              nonce: 'nonce-1',
              exp: Math.floor(Date.now() / 1000) + 300,
            }),
            token_type: 'Bearer',
            expires_in: 600,
          }),
          { status: 200 },
        );
      }
      if (url === 'https://api.example/api/session') {
        return new Response(JSON.stringify(createSessionResponse({ role: 'Owner' })), {
          status: 200,
        });
      }
      throw new Error(`unexpected ${url}`);
    });
    const auth = new AuthService(new SessionContextService());
    await auth.loadSession(fetchMock as unknown as typeof fetch);
    expect(auth.state()).toBe('ready');
    expect(history.replaceState).toHaveBeenCalledWith({}, '', '/dashboard');
    const sessionCall = fetchMock.mock.calls.find(
      (call) => String(call[0]) === 'https://api.example/api/session',
    );
    expect(sessionCall).toBeTruthy();
    expect((sessionCall?.[1] as RequestInit).headers).toMatchObject({
      Authorization: 'Bearer access-token',
    });
    expect((sessionCall?.[1] as RequestInit).credentials).toBe('omit');
    expect(location.assign).not.toHaveBeenCalledWith(expect.stringContaining('/.auth/'));
  });

  it('logs out through the provider end-session endpoint without SWA .auth fallback', async () => {
    vi.stubGlobal('__MEMORYWELL_CONFIG__', runtimeConfig);
    const { location, sessionStorage } = stubBrowser();
    sessionStorage.setItem(
      'mw-oidc-tokens',
      JSON.stringify({ accessToken: 'token', expiresAt: Date.now() + 60000, tokenType: 'Bearer' }),
    );
    const fetchMock = vi.fn(async () => new Response(JSON.stringify(discovery), { status: 200 }));
    vi.stubGlobal('fetch', fetchMock);
    const auth = new AuthService(new SessionContextService());
    await auth.logout();
    const target = new URL(String(location.assign.mock.calls[0]?.[0]));
    expect(target.origin + target.pathname).toBe(discovery.end_session_endpoint);
    expect(target.searchParams.get('post_logout_redirect_uri')).toBe('https://web.example/');
    expect(target.searchParams.get('client_id')).toBe('spa-client');
    expect(sessionStorage.removeItem).toHaveBeenCalledWith('mw-oidc-tokens');
    expect(auth.state()).toBe('signed_out');
  });

  it('uses the direct API base URL for session loading and fails closed without sign-in config', async () => {
    vi.stubGlobal('__MEMORYWELL_CONFIG__', { apiBaseUrl: 'https://api.example' });
    const { location } = stubBrowser();
    const fetchMock = vi.fn(
      async () =>
        new Response(JSON.stringify(createSessionResponse({ role: 'Observer' })), { status: 200 }),
    );
    const auth = new AuthService(new SessionContextService());
    await auth.loadSession(fetchMock as unknown as typeof fetch);
    expect(fetchMock).toHaveBeenCalledWith(
      'https://api.example/api/session',
      expect.objectContaining({ credentials: 'include' }),
    );
    await auth.login('/dashboard');
    expect(location.assign).not.toHaveBeenCalledWith(expect.stringContaining('/.auth/'));
    expect(auth.state()).toBe('error');
    expect(auth.errorMessage()).toContain('Sign-in is not configured');
  });
});
