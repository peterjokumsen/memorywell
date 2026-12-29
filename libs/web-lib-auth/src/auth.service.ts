import { Injectable, computed, signal } from '@angular/core';
import {
  clearMediaObjectUrls,
  createTraceparent,
  resolveApiBaseUrl,
  setDefaultRequestHeadersProvider,
} from '@memorywell/ts-lib-api-client';
import { clearMemoryDraftsForIdentity, isOwnerRole, type Role } from '@memorywell/ts-lib-domain';
import {
  buildAuthorizationRequest,
  clearPendingAuthorization,
  clearTokens,
  exchangeAuthorizationCode,
  loadDiscovery,
  readPendingAuthorization,
  readTokens,
  resolveOidcConfig,
  saveTokens,
  storePendingAuthorization,
  type OidcConfig,
  type OidcTokens,
} from './oidc';
import { SessionContextService } from './session-context.service';

export type SessionStatus = 'ready' | 'setup_required' | 'unassigned';
export type SessionLoadState =
  'loading' | 'signed_out' | 'ready' | 'setup_required' | 'unassigned' | 'error';

export interface SessionUser {
  userId: string;
  displayName: string;
  identityProvider: string;
}

export interface SessionMembership {
  householdId: string;
  contributorId: string;
  role: Role;
}

export interface SessionResponse {
  status: SessionStatus;
  user: SessionUser;
  memberships: SessionMembership[];
  canInitializeHousehold: boolean;
}

export interface AuthPrincipal {
  userId: string;
  userDetails: string;
  identityProvider: string;
}

const ROLE_BY_NAME: Record<string, Role> = {
  owner: 'Owner',
  'full contributor': 'Full Contributor',
  'full-contributor': 'Full Contributor',
  observer: 'Observer',
  recipient: 'Recipient',
};

export function parseSessionRole(value: unknown): Role | null {
  if (typeof value !== 'string') return null;
  const normalized = value.trim().toLowerCase();
  return ROLE_BY_NAME[normalized] ?? null;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function parseString(value: unknown): string | null {
  return typeof value === 'string' && value.trim().length > 0 ? value.trim() : null;
}

function parseSessionStatus(value: unknown): SessionStatus | null {
  if (value === 'ready' || value === 'setup_required' || value === 'unassigned') {
    return value;
  }
  return null;
}

function parseDisplayName(value: unknown, fallback: string): string {
  if (typeof value === 'string' && value.trim().length > 0) return value;
  return fallback;
}

function parseSessionUser(value: unknown): SessionUser | null {
  if (!isRecord(value)) return null;
  const userId = parseString(value['userId']);
  const identityProvider = parseString(value['identityProvider']);
  if (!userId || !identityProvider) return null;
  return {
    userId,
    displayName: parseDisplayName(value['displayName'], userId),
    identityProvider,
  };
}

function parseMembership(value: unknown): SessionMembership | null {
  if (!isRecord(value)) return null;
  const householdId = parseString(value['householdId']);
  const contributorId = parseString(value['contributorId']);
  const role = parseSessionRole(value['role']);
  if (!householdId || !contributorId || !role) return null;
  return { householdId, contributorId, role };
}

function parseMemberships(value: unknown): SessionMembership[] | null {
  if (!Array.isArray(value)) return null;
  const memberships: SessionMembership[] = [];
  for (const candidate of value) {
    const membership = parseMembership(candidate);
    if (!membership) return null;
    memberships.push(membership);
  }
  return memberships;
}

function isConsistentSession(
  status: SessionStatus,
  memberships: SessionMembership[],
  canInitializeHousehold: boolean,
): boolean {
  const hasMemberships = memberships.length > 0;
  if (status === 'ready') return hasMemberships && !canInitializeHousehold;
  if (status === 'setup_required') return !hasMemberships && canInitializeHousehold;
  return !hasMemberships && !canInitializeHousehold;
}

/**
 * Validates the BFF GET /api/session payload. Malformed or inconsistent
 * responses fail closed so the UI never infers authorization from partial data.
 */
export function parseSessionResponse(raw: unknown): SessionResponse | null {
  if (!isRecord(raw)) return null;
  const status = parseSessionStatus(raw['status']);
  if (!status) return null;
  const user = parseSessionUser(raw['user']);
  if (!user) return null;
  const canInitializeHousehold = raw['canInitializeHousehold'];
  if (typeof canInitializeHousehold !== 'boolean') return null;
  const memberships = parseMemberships(raw['memberships']);
  if (!memberships) return null;
  if (!isConsistentSession(status, memberships, canInitializeHousehold)) return null;
  return {
    status,
    user,
    memberships,
    canInitializeHousehold,
  };
}

@Injectable({ providedIn: 'root' })
export class AuthService {
  private readonly _principal = signal<AuthPrincipal | null>(null);
  private readonly _memberships = signal<SessionMembership[]>([]);
  private readonly _state = signal<SessionLoadState>('loading');
  private readonly _canInitializeHousehold = signal(false);
  private readonly _errorMessage = signal<string | null>(null);
  private loadSequence = 0;
  private lastIdentityId: string | null = null;
  private inFlightLoad: Promise<void> | null = null;

  private readonly oidcConfig: OidcConfig | null = resolveOidcConfig();

  constructor(private readonly sessionContext: SessionContextService) {
    setDefaultRequestHeadersProvider(() => this.authorizationHeaders());
  }

  get oidcEnabled(): boolean {
    return this.oidcConfig !== null;
  }

  get signInHref(): string {
    return '/';
  }

  get signOutHref(): string {
    return '/';
  }

  private authorizationHeaders(): Record<string, string> {
    const tokens = this.currentTokens();
    return tokens ? { Authorization: `Bearer ${tokens.accessToken}` } : {};
  }

  private currentTokens(): OidcTokens | null {
    return this.oidcConfig ? readTokens() : null;
  }

  async login(redirectPath = '/dashboard'): Promise<void> {
    if (!this.oidcConfig) {
      this.lastIdentityId = null;
      this._principal.set(null);
      this._memberships.set([]);
      this._canInitializeHousehold.set(false);
      this._errorMessage.set('Sign-in is not configured for this deployment.');
      this._state.set('error');
      return;
    }
    try {
      const discovery = await loadDiscovery(this.oidcConfig);
      const request = await buildAuthorizationRequest(this.oidcConfig, discovery, redirectPath);
      storePendingAuthorization(request.pending);
      if (typeof window !== 'undefined') {
        window.location.assign(request.url);
      }
    } catch {
      this.applyError();
    }
  }

  async logout(): Promise<void> {
    const config = this.oidcConfig;
    clearTokens();
    clearMediaObjectUrls();
    this.signOut();
    if (!config) return;
    try {
      const discovery = await loadDiscovery(config);
      if (discovery.end_session_endpoint && typeof window !== 'undefined') {
        const params = new URLSearchParams({
          post_logout_redirect_uri: config.postLogoutRedirectUri ?? `${window.location.origin}/`,
          client_id: config.clientId,
        });
        window.location.assign(`${discovery.end_session_endpoint}?${params.toString()}`);
      }
    } catch {
      /* local state already cleared; user can navigate manually */
    }
  }

  private async completeOidcCallback(fetchImpl: typeof fetch): Promise<boolean> {
    if (!this.oidcConfig || typeof window === 'undefined') return true;
    const url = new URL(window.location.href);
    const code = url.searchParams.get('code');
    const state = url.searchParams.get('state');
    const error = url.searchParams.get('error');
    if (!code && !error) return true;
    try {
      const pending = readPendingAuthorization();
      if (error || !code || !state || pending?.state !== state) {
        clearPendingAuthorization();
        throw new Error('Invalid authorization response');
      }
      const discovery = await loadDiscovery(this.oidcConfig, fetchImpl);
      if (pending.issuer !== discovery.issuer) {
        throw new Error('Invalid authorization response issuer');
      }
      const tokens = await exchangeAuthorizationCode(
        this.oidcConfig,
        discovery,
        code,
        pending,
        fetchImpl,
      );
      saveTokens(tokens);
      clearPendingAuthorization();
      url.searchParams.delete('code');
      url.searchParams.delete('state');
      url.searchParams.delete('session_state');
      url.searchParams.delete('iss');
      if (typeof window.history?.replaceState === 'function') {
        const target = pending.returnTo ? pending.returnTo : url.pathname + url.search + url.hash;
        window.history.replaceState({}, '', target);
      }
      return true;
    } catch {
      this.applyError();
      return false;
    }
  }

  readonly principal = this._principal.asReadonly();
  readonly memberships = this._memberships.asReadonly();
  readonly state = this._state.asReadonly();
  readonly loading = computed(() => this._state() === 'loading');
  readonly isAuthenticated = computed(
    () =>
      this._state() === 'ready' ||
      this._state() === 'setup_required' ||
      this._state() === 'unassigned',
  );
  readonly signedOut = computed(() => this._state() === 'signed_out');
  readonly sessionError = computed(() => this._state() === 'error');
  readonly errorMessage = computed(
    () => this._errorMessage() ?? 'We could not load your session. Please try again.',
  );
  readonly unassigned = computed(() => this._state() === 'unassigned');
  readonly setupRequired = computed(() => this._state() === 'setup_required');
  readonly canInitializeHousehold = computed(
    () => this._state() === 'setup_required' && this._canInitializeHousehold(),
  );
  readonly activeMembership = computed(() => {
    if (this._state() !== 'ready') return undefined;
    const memberships = this._memberships();
    const activeHouseholdId = this.sessionContext.activeHouseholdId();
    if (activeHouseholdId) {
      const selected = memberships.find(
        (membership) => membership.householdId === activeHouseholdId,
      );
      if (selected) return selected;
    }
    return memberships.length === 1 ? memberships[0] : undefined;
  });
  readonly currentRole = computed<Role | undefined>(() => this.activeMembership()?.role);
  readonly isOwner = computed(() => isOwnerRole(this.currentRole()));

  /**
   * Loads the session once for shell startup, guards and route transitions.
   * Concurrent callers share the in-flight request; explicit refresh/sign-out
   * flows keep using loadSession so they can still invalidate prior attempts.
   */
  async ensureSessionLoaded(fetchImpl: typeof fetch = fetch): Promise<void> {
    if (this._state() !== 'loading') return;
    if (this.inFlightLoad) return this.inFlightLoad;
    return this.loadSession(fetchImpl);
  }

  async loadSession(fetchImpl: typeof fetch = fetch): Promise<void> {
    const run = this.performLoad(fetchImpl);
    this.inFlightLoad = run;
    try {
      await run;
    } finally {
      if (this.inFlightLoad === run) {
        this.inFlightLoad = null;
      }
    }
  }

  private hasOidcCallback(): boolean {
    if (!this.oidcConfig || typeof window === 'undefined') return false;
    const params = new URLSearchParams(window.location.search);
    return params.has('code') || params.has('error');
  }

  private async performLoad(fetchImpl: typeof fetch): Promise<void> {
    const sequence = ++this.loadSequence;
    this.beginLoading();
    if (this.hasOidcCallback()) {
      const callbackOk = await this.completeOidcCallback(fetchImpl);
      if (!this.isCurrentLoad(sequence) || !callbackOk) return;
    }
    const tokens = this.currentTokens();
    if (this.oidcConfig && !tokens) {
      this.applySignedOut();
      return;
    }
    try {
      const response = await fetchImpl(`${resolveApiBaseUrl()}/api/session`, {
        credentials: this.oidcConfig ? 'omit' : 'include',
        headers: {
          Accept: 'application/json',
          traceparent: createTraceparent(),
          ...this.authorizationHeaders(),
        },
      });
      if (!this.isCurrentLoad(sequence)) return;
      if (response.status === 401) {
        clearTokens();
        clearMediaObjectUrls();
        this.applySignedOut();
        return;
      }
      if (!response.ok) {
        this.applyError();
        return;
      }
      const data = parseSessionResponse(await response.json());
      if (!this.isCurrentLoad(sequence)) return;
      if (!data) {
        this.applyError();
        return;
      }
      this.applySession(data);
    } catch {
      if (this.isCurrentLoad(sequence)) {
        this.applyError();
      }
    }
  }

  async refreshSession(fetchImpl: typeof fetch = fetch): Promise<void> {
    await this.loadSession(fetchImpl);
  }

  signOut(): void {
    clearTokens();
    clearMediaObjectUrls();
    this.loadSequence++;
    this.applySignedOut();
  }

  private beginLoading(): void {
    this._state.set('loading');
    if (this._principal()?.userId) {
      this.lastIdentityId = this._principal()?.userId ?? null;
    }
    this._principal.set(null);
    this._memberships.set([]);
    this._canInitializeHousehold.set(false);
    this._errorMessage.set(null);
    this.sessionContext.clear();
  }

  private isCurrentLoad(sequence: number): boolean {
    return sequence === this.loadSequence;
  }

  private applySignedOut(): void {
    clearMediaObjectUrls();
    this.clearRememberedDrafts();
    this._principal.set(null);
    this._memberships.set([]);
    this._canInitializeHousehold.set(false);
    this._errorMessage.set(null);
    this._state.set('signed_out');
    this.sessionContext.clear();
  }

  private applyError(): void {
    this.clearRememberedDrafts();
    this._principal.set(null);
    this._memberships.set([]);
    this._canInitializeHousehold.set(false);
    this._errorMessage.set('We could not load your session. Please try again.');
    this._state.set('error');
    this.sessionContext.clear();
  }

  private applySession(session: SessionResponse): void {
    if (this.lastIdentityId && this.lastIdentityId !== session.user.userId) {
      clearMemoryDraftsForIdentity(this.lastIdentityId);
      clearMediaObjectUrls();
    }
    if (session.status !== 'ready') {
      clearMemoryDraftsForIdentity(session.user.userId);
    }
    this.lastIdentityId = session.user.userId;
    this._principal.set({
      userId: session.user.userId,
      userDetails: session.user.displayName,
      identityProvider: session.user.identityProvider,
    });
    this._memberships.set(session.memberships);
    this._canInitializeHousehold.set(session.canInitializeHousehold);
    this._errorMessage.set(null);
    this.sessionContext.clear();
    if (session.status === 'ready') {
      this.sessionContext.selectHousehold(session.memberships[0].householdId);
    }
    this._state.set(session.status);
  }

  private clearRememberedDrafts(): void {
    if (this.lastIdentityId) {
      clearMemoryDraftsForIdentity(this.lastIdentityId);
    }
    this.lastIdentityId = null;
  }
}
