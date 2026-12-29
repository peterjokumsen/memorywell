import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  buildAuthorizationRequest,
  createPkcePair,
  exchangeAuthorizationCode,
  validateIdTokenClaims,
  type OidcConfig,
  type OidcDiscovery,
} from './oidc';

const config: OidcConfig = {
  authority: 'https://tenant.ciamlogin.com/t/v2.0',
  clientId: 'spa-client',
  redirectUri: 'https://web.example/',
  scopes: ['openid', 'profile', 'api://api/access_as_user'],
  resource: 'api://api',
};

const discovery: OidcDiscovery = {
  authorization_endpoint: 'https://tenant.ciamlogin.com/t/oauth2/v2.0/authorize',
  token_endpoint: 'https://tenant.ciamlogin.com/t/oauth2/v2.0/token',
  issuer: 'https://tenant.ciamlogin.com/t/v2.0',
};

function encodeSegment(value: unknown): string {
  return btoa(JSON.stringify(value)).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
}

function fakeIdToken(claims: Record<string, unknown>): string {
  return `${encodeSegment({ alg: 'RS256' })}.${encodeSegment(claims)}.sig`;
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('OIDC PKCE helpers', () => {
  it('creates an S256 PKCE challenge and authorization-code request', async () => {
    const pair = await createPkcePair();
    expect(pair.verifier.length).toBeGreaterThan(32);
    expect(pair.challenge).not.toBe(pair.verifier);
    expect(pair.challenge).toMatch(/^[A-Za-z0-9_-]+$/);
    const request = await buildAuthorizationRequest(config, discovery);
    const url = new URL(request.url);
    expect(url.searchParams.get('response_type')).toBe('code');
    expect(url.searchParams.get('client_id')).toBe('spa-client');
    expect(url.searchParams.get('code_challenge_method')).toBe('S256');
    expect(url.searchParams.get('scope')).toContain('api://api/access_as_user');
    expect(url.searchParams.get('resource')).toBe('api://api');
    expect(url.searchParams.get('state')).toBe(request.pending.state);
    expect(request.pending.issuer).toBe(discovery.issuer);
  });

  it('exchanges an authorization code using the verifier and validates ID token claims', async () => {
    const now = Math.floor(Date.now() / 1000);
    const idToken = fakeIdToken({
      iss: discovery.issuer,
      aud: 'spa-client',
      nonce: 'nonce-1',
      exp: now + 300,
    });
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(
        JSON.stringify({
          access_token: 'access-token',
          id_token: idToken,
          token_type: 'Bearer',
          expires_in: 600,
        }),
        { status: 200, headers: { 'Content-Type': 'application/json' } },
      ),
    );
    const pending = {
      state: 'state-1',
      nonce: 'nonce-1',
      codeVerifier: 'verifier-1',
      issuer: discovery.issuer,
      redirectUri: 'https://web.example/',
    };
    const tokens = await exchangeAuthorizationCode(
      config,
      discovery,
      'code-1',
      pending,
      fetchMock as unknown as typeof fetch,
    );
    expect(tokens.accessToken).toBe('access-token');
    expect(tokens.expiresAt).toBeGreaterThan(Date.now());
    const body = String((fetchMock.mock.calls[0][1] as RequestInit).body);
    expect(body).toContain('code_verifier=verifier-1');
    expect(body).toContain('grant_type=authorization_code');
    expect(body).not.toContain('client_secret');
    expect(
      validateIdTokenClaims(idToken, {
        nonce: 'wrong',
        issuer: discovery.issuer,
        clientId: 'spa-client',
      }),
    ).toBe(false);
    expect(
      validateIdTokenClaims(idToken, {
        nonce: 'nonce-1',
        issuer: 'https://evil',
        clientId: 'spa-client',
      }),
    ).toBe(false);
  });

  it('rejects non-bearer or missing access tokens', async () => {
    await expect(
      exchangeAuthorizationCode(
        config,
        discovery,
        'code',
        {
          state: 's',
          nonce: 'n',
          codeVerifier: 'v',
          issuer: discovery.issuer,
          redirectUri: 'https://web.example/',
        },
        vi
          .fn()
          .mockResolvedValue(
            new Response(JSON.stringify({ token_type: 'Bearer' }), { status: 200 }),
          ) as unknown as typeof fetch,
      ),
    ).rejects.toThrow();
  });
});

describe('OIDC configuration, discovery, storage and errors', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('resolves runtime OIDC configuration and defaults scopes', async () => {
    const { resolveOidcConfig, discoveryUrlFor } = await import('./oidc');
    vi.stubGlobal('__MEMORYWELL_CONFIG__', {});
    expect(resolveOidcConfig()).toBeNull();
    vi.stubGlobal('__MEMORYWELL_CONFIG__', { auth: { authority: '  ', clientId: 'x' } });
    expect(resolveOidcConfig()).toBeNull();
    vi.stubGlobal('__MEMORYWELL_CONFIG__', {
      auth: { authority: 'https://tenant.example/v2.0/', clientId: ' spa ' },
    });
    const resolved = resolveOidcConfig();
    expect(resolved).toEqual({
      authority: 'https://tenant.example/v2.0',
      clientId: 'spa',
      redirectUri: undefined,
      postLogoutRedirectUri: undefined,
      scopes: ['openid', 'profile', 'offline_access'],
      discoveryUrl: undefined,
      resource: undefined,
      audience: undefined,
    });
    expect(discoveryUrlFor(resolved!)).toBe(
      'https://tenant.example/v2.0/.well-known/openid-configuration',
    );
    vi.stubGlobal('__MEMORYWELL_CONFIG__', {
      auth: {
        authority: 'https://tenant.example/v2.0',
        clientId: 'spa',
        discoveryUrl: 'https://tenant.example/custom-discovery',
      },
    });
    expect(discoveryUrlFor(resolveOidcConfig()!)).toBe('https://tenant.example/custom-discovery');
  });

  it('loads discovery metadata and rejects failed or incomplete responses', async () => {
    const { loadDiscovery } = await import('./oidc');
    const ok = vi.fn().mockResolvedValue(
      new Response(
        JSON.stringify({
          ...discovery,
          end_session_endpoint: 'https://tenant.example/logout',
          jwks_uri: 'https://tenant.example/keys',
        }),
        { status: 200 },
      ),
    );
    expect(await loadDiscovery(config, ok as unknown as typeof fetch)).toEqual({
      ...discovery,
      end_session_endpoint: 'https://tenant.example/logout',
      jwks_uri: 'https://tenant.example/keys',
    });
    await expect(
      loadDiscovery(
        config,
        vi.fn().mockResolvedValue(new Response('{}', { status: 503 })) as unknown as typeof fetch,
      ),
    ).rejects.toThrow('OIDC discovery failed');
    await expect(
      loadDiscovery(
        config,
        vi
          .fn()
          .mockResolvedValue(
            new Response(JSON.stringify({ issuer: discovery.issuer }), { status: 200 }),
          ) as unknown as typeof fetch,
      ),
    ).rejects.toThrow(TypeError);
    await expect(
      loadDiscovery(
        config,
        vi.fn().mockResolvedValue(
          new Response(
            JSON.stringify({
              ...discovery,
              issuer: 'https://other.example/v2.0',
            }),
            { status: 200 },
          ),
        ) as unknown as typeof fetch,
      ),
    ).rejects.toThrow('OIDC discovery issuer mismatch');
  });

  it('stores, validates and clears pending authorization and tokens safely', async () => {
    const oidc = await import('./oidc');
    const values = new Map<string, string>();
    vi.stubGlobal('sessionStorage', {
      getItem: vi.fn((key: string) => values.get(key) ?? null),
      setItem: vi.fn((key: string, value: string) => values.set(key, value)),
      removeItem: vi.fn((key: string) => values.delete(key)),
    });
    const request = await oidc.buildAuthorizationRequest(config, discovery);
    oidc.storePendingAuthorization(request.pending);
    expect(oidc.readPendingAuthorization()).toEqual(request.pending);
    values.set('mw-oidc-pending', '{');
    expect(oidc.readPendingAuthorization()).toBeNull();
    values.set('mw-oidc-pending', JSON.stringify({ state: 1 }));
    expect(oidc.readPendingAuthorization()).toBeNull();
    oidc.clearPendingAuthorization();
    expect(oidc.readPendingAuthorization()).toBeNull();

    oidc.saveTokens({ accessToken: 'token', expiresAt: Date.now() + 60000, tokenType: 'Bearer' });
    expect(oidc.readTokens()?.accessToken).toBe('token');
    values.set('mw-oidc-tokens', '{');
    expect(oidc.readTokens()).toBeNull();
    values.set('mw-oidc-tokens', JSON.stringify({ accessToken: 'x', expiresAt: Date.now() - 1 }));
    expect(oidc.readTokens()).toBeNull();
    oidc.clearTokens();
    expect(oidc.readTokens()).toBeNull();
  });

  it('uses sessionStorage fallbacks and default redirect URIs in browser and node contexts', async () => {
    const oidc = await import('./oidc');
    const originalStorage = Object.getOwnPropertyDescriptor(globalThis, 'sessionStorage');
    vi.stubGlobal('sessionStorage', undefined);
    expect(oidc.readPendingAuthorization()).toBeNull();
    const originalDescriptor = Object.getOwnPropertyDescriptor(globalThis, 'sessionStorage');
    Object.defineProperty(globalThis, 'sessionStorage', {
      configurable: true,
      get() {
        throw new Error('blocked');
      },
    });
    expect(oidc.readTokens()).toBeNull();
    if (originalDescriptor) {
      Object.defineProperty(globalThis, 'sessionStorage', originalDescriptor);
    } else {
      delete (globalThis as { sessionStorage?: Storage }).sessionStorage;
    }
    const request = await oidc.buildAuthorizationRequest(
      { ...config, redirectUri: undefined },
      discovery,
    );
    // No window in this test environment: fall back to root path.
    expect(request.pending.redirectUri).toBe('/');
    vi.stubGlobal('window', { location: { origin: 'https://web.example' } });
    const withWindow = await oidc.buildAuthorizationRequest(
      { ...config, redirectUri: undefined },
      discovery,
    );
    expect(withWindow.pending.redirectUri).toBe('https://web.example/');
    if (originalStorage) {
      Object.defineProperty(globalThis, 'sessionStorage', originalStorage);
    }
  });

  it('validates ID token claims including array audiences, expiry and malformed tokens', () => {
    const now = Math.floor(Date.now() / 1000);
    const good = fakeIdToken({
      iss: discovery.issuer,
      aud: ['spa-client', 'other'],
      nonce: 'nonce-1',
      exp: now + 300,
    });
    expect(
      validateIdTokenClaims(good, {
        nonce: 'nonce-1',
        issuer: discovery.issuer,
        clientId: 'spa-client',
      }),
    ).toBe(true);
    expect(
      validateIdTokenClaims(undefined, {
        nonce: 'n',
        issuer: discovery.issuer,
        clientId: 'spa-client',
      }),
    ).toBe(false);
    expect(
      validateIdTokenClaims(
        fakeIdToken({
          iss: discovery.issuer,
          aud: 'spa-client',
          azp: 'other-client',
          nonce: 'nonce-1',
          exp: now + 300,
        }),
        { nonce: 'nonce-1', issuer: discovery.issuer, clientId: 'spa-client' },
      ),
    ).toBe(false);
    expect(
      validateIdTokenClaims(
        fakeIdToken({
          iss: 'https://other.example/v2.0',
          aud: 'spa-client',
          nonce: 'nonce-1',
          exp: now + 300,
        }),
        { nonce: 'nonce-1', issuer: discovery.issuer, clientId: 'spa-client' },
      ),
    ).toBe(false);
    expect(
      validateIdTokenClaims('not-a-token', {
        nonce: 'n',
        issuer: discovery.issuer,
        clientId: 'spa-client',
      }),
    ).toBe(false);
    expect(
      validateIdTokenClaims(
        fakeIdToken({ iss: discovery.issuer, aud: 'spa-client', nonce: 'n', exp: now - 1 }),
        { nonce: 'n', issuer: discovery.issuer, clientId: 'spa-client' },
      ),
    ).toBe(false);
  });

  it('rejects exchange failures, missing access tokens and invalid ID tokens', async () => {
    const pending = {
      state: 'state-1',
      nonce: 'nonce-1',
      codeVerifier: 'verifier-1',
      issuer: discovery.issuer,
      redirectUri: 'https://web.example/',
    };
    const failure = vi
      .fn()
      .mockResolvedValue(new Response('{}', { status: 500 })) as unknown as typeof fetch;
    await expect(
      exchangeAuthorizationCode(config, discovery, 'c', pending, failure),
    ).rejects.toThrow('OIDC token exchange failed');
    const nonBearer = vi
      .fn()
      .mockResolvedValue(
        new Response(JSON.stringify({ access_token: 'a', token_type: 'MAC' }), { status: 200 }),
      ) as unknown as typeof fetch;
    await expect(
      exchangeAuthorizationCode(config, discovery, 'c', pending, nonBearer),
    ).rejects.toThrow('Unsupported token type');
    const invalidId = vi.fn().mockResolvedValue(
      new Response(
        JSON.stringify({
          access_token: 'a',
          token_type: 'Bearer',
          id_token: fakeIdToken({
            iss: discovery.issuer,
            aud: 'spa-client',
            nonce: 'wrong',
            exp: Math.floor(Date.now() / 1000) + 300,
          }),
        }),
        { status: 200 },
      ),
    ) as unknown as typeof fetch;
    await expect(
      exchangeAuthorizationCode(config, discovery, 'c', pending, invalidId),
    ).rejects.toThrow('Invalid ID token');
  });
});
