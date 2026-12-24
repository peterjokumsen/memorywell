import { Injectable, computed, signal } from '@angular/core';
import { isOwnerRole, type Role } from '@memorywell/ts-lib-domain';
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

/**
 * Validates the BFF GET /api/session payload. Malformed or inconsistent
 * responses fail closed so the UI never infers authorization from partial data.
 */
export function parseSessionResponse(raw: unknown): SessionResponse | null {
  if (!isRecord(raw)) return null;
  const status = raw['status'];
  if (status !== 'ready' && status !== 'setup_required' && status !== 'unassigned') {
    return null;
  }
  const user = raw['user'];
  if (!isRecord(user)) return null;
  const userId = parseString(user['userId']);
  const identityProvider = parseString(user['identityProvider']);
  if (!userId || !identityProvider) return null;
  const displayName =
    typeof user['displayName'] === 'string' && user['displayName'].trim().length > 0
      ? user['displayName']
      : userId;
  const canInitializeHousehold = raw['canInitializeHousehold'];
  if (typeof canInitializeHousehold !== 'boolean') return null;
  const rawMemberships = raw['memberships'];
  if (!Array.isArray(rawMemberships)) return null;

  const memberships: SessionMembership[] = [];
  for (const candidate of rawMemberships) {
    if (!isRecord(candidate)) return null;
    const householdId = parseString(candidate['householdId']);
    const contributorId = parseString(candidate['contributorId']);
    const role = parseSessionRole(candidate['role']);
    if (!householdId || !contributorId || !role) return null;
    memberships.push({ householdId, contributorId, role });
  }

  if (status === 'ready' && memberships.length === 0) return null;
  if (status !== 'ready' && memberships.length > 0) return null;
  if (canInitializeHousehold !== (status === 'setup_required')) return null;
  if (status === 'setup_required' && memberships.length > 0) return null;

  return {
    status,
    user: { userId, displayName, identityProvider },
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

  constructor(private readonly sessionContext: SessionContextService) {}

  async loadSession(fetchImpl: typeof fetch = fetch): Promise<void> {
    this._state.set('loading');
    this._errorMessage.set(null);
    try {
      const response = await fetchImpl('/api/session', {
        credentials: 'include',
        headers: { Accept: 'application/json' },
      });
      if (response.status === 401) {
        this.applySignedOut();
        return;
      }
      if (!response.ok) {
        this.applyError();
        return;
      }
      const data = parseSessionResponse(await response.json());
      if (!data) {
        this.applyError();
        return;
      }
      this.applySession(data);
    } catch {
      this.applyError();
    }
  }

  async refreshSession(fetchImpl: typeof fetch = fetch): Promise<void> {
    await this.loadSession(fetchImpl);
  }

  signOut(): void {
    this.applySignedOut();
    this._state.set('signed_out');
  }

  private applySignedOut(): void {
    this._principal.set(null);
    this._memberships.set([]);
    this._canInitializeHousehold.set(false);
    this._errorMessage.set(null);
    this._state.set('signed_out');
    this.sessionContext.clear();
  }

  private applyError(): void {
    this._principal.set(null);
    this._memberships.set([]);
    this._canInitializeHousehold.set(false);
    this._errorMessage.set('We could not load your session. Please try again.');
    this._state.set('error');
    this.sessionContext.clear();
  }

  private applySession(session: SessionResponse): void {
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
}
