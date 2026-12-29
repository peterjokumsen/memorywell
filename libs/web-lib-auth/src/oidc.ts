import { getRuntimeConfig } from '@memorywell/ts-lib-api-client';

export interface OidcConfig {
  authority: string;
  clientId: string;
  redirectUri?: string;
  postLogoutRedirectUri?: string;
  scopes: string[];
  discoveryUrl?: string;
  resource?: string;
  audience?: string;
}

export interface OidcDiscovery {
  authorization_endpoint: string;
  token_endpoint: string;
  issuer: string;
  end_session_endpoint?: string;
  jwks_uri?: string;
}

export interface OidcTokens {
  accessToken: string;
  idToken?: string;
  expiresAt: number;
  tokenType: string;
}

interface PendingAuthorization {
  state: string;
  nonce: string;
  codeVerifier: string;
  issuer: string;
  redirectUri: string;
  returnTo?: string;
}

const PENDING_KEY = 'mw-oidc-pending';
const TOKENS_KEY = 'mw-oidc-tokens';

function base64Url(bytes: Uint8Array): string {
  let binary = '';
  for (const byte of bytes) binary += String.fromCodePoint(byte);
  return btoa(binary).replaceAll('+', '-').replaceAll('/', '_').replaceAll('=', '');
}

export function randomUrlSafe(length = 32): string {
  const bytes = new Uint8Array(length);
  globalThis.crypto.getRandomValues(bytes);
  return base64Url(bytes);
}

export async function createPkcePair(): Promise<{ verifier: string; challenge: string }> {
  const verifier = randomUrlSafe(48);
  const digest = await globalThis.crypto.subtle.digest(
    'SHA-256',
    new TextEncoder().encode(verifier),
  );
  return { verifier, challenge: base64Url(new Uint8Array(digest)) };
}

export function resolveOidcConfig(): OidcConfig | null {
  const auth = getRuntimeConfig().auth;
  if (!auth || typeof auth.authority !== 'string' || typeof auth.clientId !== 'string') {
    return null;
  }
  const authority = auth.authority.trim().replace(/\/$/, '');
  const clientId = auth.clientId.trim();
  if (!authority || !clientId) return null;
  return {
    authority,
    clientId,
    redirectUri: auth.redirectUri,
    postLogoutRedirectUri: auth.postLogoutRedirectUri,
    scopes:
      auth.scopes && auth.scopes.length > 0
        ? [...auth.scopes]
        : ['openid', 'profile', 'offline_access'],
    discoveryUrl: auth.discoveryUrl,
    resource: auth.resource,
    audience: auth.audience,
  };
}

function sessionStore(): Storage | null {
  try {
    return typeof sessionStorage === 'undefined' ? null : sessionStorage;
  } catch {
    return null;
  }
}

function defaultRedirectUri(config: OidcConfig): string {
  if (config.redirectUri) return config.redirectUri;
  if (typeof window !== 'undefined' && window.location?.origin) {
    return `${window.location.origin}/`;
  }
  return '/';
}

export function discoveryUrlFor(config: OidcConfig): string {
  return config.discoveryUrl ?? `${config.authority}/.well-known/openid-configuration`;
}

function normalizedIssuer(value: string): string {
  let trimmed = value.trim();
  while (trimmed.endsWith('/')) {
    trimmed = trimmed.slice(0, -1);
  }
  return trimmed;
}

function isSecureEndpoint(value: string | undefined): boolean {
  if (typeof value !== 'string' || !value.trim()) return false;
  try {
    const parsed = new URL(value);
    return parsed.protocol === 'https:' && Boolean(parsed.hostname);
  } catch {
    return false;
  }
}

export async function loadDiscovery(
  config: OidcConfig,
  fetchImpl: typeof fetch = fetch,
): Promise<OidcDiscovery> {
  const response = await fetchImpl(discoveryUrlFor(config), {
    headers: { Accept: 'application/json' },
    credentials: 'omit',
  });
  if (!response.ok) throw new Error('OIDC discovery failed');
  const raw = (await response.json()) as Partial<OidcDiscovery>;
  if (
    typeof raw.authorization_endpoint !== 'string' ||
    typeof raw.token_endpoint !== 'string' ||
    typeof raw.issuer !== 'string' ||
    !isSecureEndpoint(raw.authorization_endpoint) ||
    !isSecureEndpoint(raw.token_endpoint)
  ) {
    throw new TypeError('OIDC discovery metadata is incomplete');
  }
  if (normalizedIssuer(raw.issuer) !== normalizedIssuer(config.authority)) {
    throw new Error('OIDC discovery issuer mismatch');
  }
  if (raw.end_session_endpoint !== undefined && !isSecureEndpoint(raw.end_session_endpoint)) {
    throw new TypeError('OIDC discovery logout endpoint is invalid');
  }
  if (raw.jwks_uri !== undefined && !isSecureEndpoint(raw.jwks_uri)) {
    throw new TypeError('OIDC discovery JWKS endpoint is invalid');
  }
  return {
    authorization_endpoint: raw.authorization_endpoint,
    token_endpoint: raw.token_endpoint,
    issuer: raw.issuer,
    end_session_endpoint: raw.end_session_endpoint,
    jwks_uri: raw.jwks_uri,
  };
}

export function storePendingAuthorization(pending: PendingAuthorization): void {
  sessionStore()?.setItem(PENDING_KEY, JSON.stringify(pending));
}

export function readPendingAuthorization(): PendingAuthorization | null {
  const raw = sessionStore()?.getItem(PENDING_KEY);
  if (!raw) return null;
  try {
    const parsed = JSON.parse(raw) as Partial<PendingAuthorization>;
    if (
      typeof parsed.state !== 'string' ||
      typeof parsed.nonce !== 'string' ||
      typeof parsed.codeVerifier !== 'string' ||
      typeof parsed.issuer !== 'string' ||
      typeof parsed.redirectUri !== 'string'
    ) {
      return null;
    }
    return parsed as PendingAuthorization;
  } catch {
    return null;
  }
}

export function clearPendingAuthorization(): void {
  sessionStore()?.removeItem(PENDING_KEY);
}

export function safeReturnTo(value: string | undefined): string {
  const candidate = (value ?? '').trim();
  if (
    candidate.startsWith('/') &&
    !candidate.startsWith('//') &&
    !candidate.includes('\\') &&
    !/[\r\n]/.test(candidate)
  ) {
    return candidate;
  }
  return '/dashboard';
}

export async function buildAuthorizationRequest(
  config: OidcConfig,
  discovery: OidcDiscovery,
  returnTo = '/dashboard',
): Promise<{ url: string; pending: PendingAuthorization }> {
  const pair = await createPkcePair();
  const pending: PendingAuthorization = {
    state: randomUrlSafe(24),
    nonce: randomUrlSafe(24),
    codeVerifier: pair.verifier,
    issuer: discovery.issuer,
    redirectUri: defaultRedirectUri(config),
    returnTo: safeReturnTo(returnTo),
  };
  const params = new URLSearchParams({
    response_type: 'code',
    client_id: config.clientId,
    redirect_uri: pending.redirectUri,
    scope: config.scopes.join(' '),
    state: pending.state,
    nonce: pending.nonce,
    code_challenge: pair.challenge,
    code_challenge_method: 'S256',
  });
  if (config.resource) params.set('resource', config.resource);
  return { url: `${discovery.authorization_endpoint}?${params.toString()}`, pending };
}

function decodeJwtPayload(token: string): Record<string, unknown> | null {
  const parts = token.split('.');
  if (parts.length < 2) return null;
  try {
    const normalized = parts[1].replaceAll('-', '+').replaceAll('_', '/');
    const padded = normalized.padEnd(Math.ceil(normalized.length / 4) * 4, '=');
    const parsed = JSON.parse(atob(padded)) as unknown;
    return parsed && typeof parsed === 'object' && !Array.isArray(parsed)
      ? (parsed as Record<string, unknown>)
      : null;
  } catch {
    return null;
  }
}

export function validateIdTokenClaims(
  idToken: string | undefined,
  expected: { nonce: string; issuer: string; clientId: string },
): boolean {
  if (!idToken) return false;
  const claims = decodeJwtPayload(idToken);
  if (!claims) return false;
  const audience = claims['aud'];
  const audienceMatches = Array.isArray(audience)
    ? audience.includes(expected.clientId)
    : audience === expected.clientId;
  const authorizedParty = claims['azp'];
  const partyMatches =
    authorizedParty === undefined ||
    (typeof authorizedParty === 'string' && authorizedParty === expected.clientId);
  const now = Math.floor(Date.now() / 1000);
  const expires = typeof claims['exp'] === 'number' ? claims['exp'] : 0;
  const notBefore = typeof claims['nbf'] === 'number' ? claims['nbf'] : 0;
  const issuedAt = typeof claims['iat'] === 'number' ? claims['iat'] : 0;
  return (
    typeof claims['iss'] === 'string' &&
    normalizedIssuer(claims['iss']) === normalizedIssuer(expected.issuer) &&
    audienceMatches &&
    partyMatches &&
    claims['nonce'] === expected.nonce &&
    expires > now &&
    notBefore <= now + 60 &&
    issuedAt <= now + 60
  );
}

export async function exchangeAuthorizationCode(
  config: OidcConfig,
  discovery: OidcDiscovery,
  code: string,
  pending: PendingAuthorization,
  fetchImpl: typeof fetch = fetch,
): Promise<OidcTokens> {
  if (
    normalizedIssuer(discovery.issuer) !== normalizedIssuer(config.authority) ||
    normalizedIssuer(pending.issuer) !== normalizedIssuer(discovery.issuer)
  ) {
    throw new Error('OIDC issuer mismatch');
  }
  const body = new URLSearchParams({
    grant_type: 'authorization_code',
    client_id: config.clientId,
    code,
    redirect_uri: pending.redirectUri,
    code_verifier: pending.codeVerifier,
  });
  if (config.resource) body.set('resource', config.resource);
  const response = await fetchImpl(discovery.token_endpoint, {
    method: 'POST',
    headers: { 'Content-Type': 'application/x-www-form-urlencoded', Accept: 'application/json' },
    body: body.toString(),
    credentials: 'omit',
  });
  if (!response.ok) throw new Error('OIDC token exchange failed');
  const payload = (await response.json()) as Record<string, unknown>;
  const accessToken = payload['access_token'];
  if (typeof accessToken !== 'string' || !accessToken) {
    throw new Error('OIDC token response missing access_token');
  }
  const tokenType = typeof payload['token_type'] === 'string' ? payload['token_type'] : 'Bearer';
  if (tokenType.toLowerCase() !== 'bearer') throw new Error('Unsupported token type');
  const expiresIn = typeof payload['expires_in'] === 'number' ? payload['expires_in'] : 3600;
  const idToken = typeof payload['id_token'] === 'string' ? payload['id_token'] : undefined;
  const expectsIdToken = config.scopes.includes('openid') || idToken !== undefined;
  if (
    expectsIdToken &&
    !validateIdTokenClaims(idToken, {
      nonce: pending.nonce,
      issuer: discovery.issuer,
      clientId: config.clientId,
    })
  ) {
    throw new Error('Invalid ID token');
  }
  return {
    accessToken,
    idToken,
    expiresAt: Date.now() + expiresIn * 1000,
    tokenType,
  };
}

export function saveTokens(tokens: OidcTokens): void {
  sessionStore()?.setItem(TOKENS_KEY, JSON.stringify(tokens));
}

export function readTokens(): OidcTokens | null {
  const raw = sessionStore()?.getItem(TOKENS_KEY);
  if (!raw) return null;
  try {
    const parsed = JSON.parse(raw) as Partial<OidcTokens>;
    if (
      typeof parsed.accessToken !== 'string' ||
      !parsed.accessToken ||
      typeof parsed.expiresAt !== 'number' ||
      parsed.expiresAt <= Date.now()
    ) {
      clearTokens();
      return null;
    }
    return {
      accessToken: parsed.accessToken,
      idToken: typeof parsed.idToken === 'string' ? parsed.idToken : undefined,
      expiresAt: parsed.expiresAt,
      tokenType: typeof parsed.tokenType === 'string' ? parsed.tokenType : 'Bearer',
    };
  } catch {
    return null;
  }
}

export function clearTokens(): void {
  sessionStore()?.removeItem(TOKENS_KEY);
}
