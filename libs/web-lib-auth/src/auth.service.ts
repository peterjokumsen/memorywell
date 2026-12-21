import { Injectable, computed, isDevMode, signal } from '@angular/core';
import { isOwnerRole, type Role } from '@memorywell/ts-lib-domain';

export interface AuthClaim {
  typ?: string;
  type?: string;
  val?: string;
  value?: string;
}

export interface AuthPrincipal {
  userId: string;
  userDetails: string;
  roles?: string[];
  claims?: AuthClaim[];
}

const ROLE_CLAIM_TYPES = new Set([
  'roles',
  'role',
  'http://schemas.microsoft.com/ws/2008/06/identity/claims/role',
  'http://schemas.microsoft.com/ws/2008/06/identity/claims/roles',
]);

const ROLE_PRIORITY: Record<Role, number> = {
  Owner: 4,
  'Full Contributor': 3,
  Recipient: 2,
  Observer: 1,
};

function parseRole(value: string | undefined): Role | null {
  if (!value) return null;
  const normalized = value.trim().toLowerCase();
  switch (normalized) {
    case 'owner':
    case 'admin':
    case 'administrator':
      return 'Owner';
    case 'full contributor':
    case 'full-contributor':
    case 'full_contributor':
    case 'contributor':
      return 'Full Contributor';
    case 'observer':
    case 'guest':
    case 'viewer':
      return 'Observer';
    case 'recipient':
      return 'Recipient';
    default:
      return null;
  }
}

/** Maps Easy Auth / Static Web App role claims to a single domain role. */
export function deriveRole(roles: readonly string[] | undefined): Role | undefined {
  const parsed = (roles ?? [])
    .map((role) => parseRole(role))
    .filter((role): role is Role => role !== null);
  if (parsed.length === 0) return undefined;
  const sorted = [...parsed].sort((left, right) => ROLE_PRIORITY[right] - ROLE_PRIORITY[left]);
  return sorted[0];
}

function rolesFromPrincipal(principal: AuthPrincipal | null): string[] {
  if (!principal) return [];
  const roles = [...(principal.roles ?? [])];
  for (const claim of principal.claims ?? []) {
    const type = claim.typ ?? claim.type;
    if (type && ROLE_CLAIM_TYPES.has(type)) {
      roles.push(claim.val ?? claim.value ?? '');
    }
  }
  return roles;
}

@Injectable({ providedIn: 'root' })
export class AuthService {
  private readonly _principal = signal<AuthPrincipal | null>(null);
  private readonly _loading = signal<boolean>(true);
  private readonly _devRole = signal<Role | null>(null);

  readonly principal = this._principal.asReadonly();
  readonly loading = this._loading.asReadonly();
  readonly isAuthenticated = computed(() => this._principal() !== null);
  readonly currentRole = computed<Role | undefined>(() => {
    const override = this._devRole();
    if (override) return override;
    return deriveRole(rolesFromPrincipal(this._principal()));
  });
  readonly isOwner = computed(() => isOwnerRole(this.currentRole()));

  async loadSession(fetchImpl: typeof fetch = fetch): Promise<void> {
    this._loading.set(true);
    try {
      const response = await fetchImpl('/.auth/me', { credentials: 'include' });
      if (!response.ok) {
        this._principal.set(null);
        this._devRole.set(null);
        return;
      }
      const data = (await response.json()) as {
        clientPrincipal?: {
          userId: string;
          userDetails?: string;
          userRoles?: string[];
          claims?: AuthClaim[];
        };
      } | null;
      if (data?.clientPrincipal) {
        this._principal.set({
          userId: data.clientPrincipal.userId,
          userDetails: data.clientPrincipal.userDetails ?? data.clientPrincipal.userId,
          roles: data.clientPrincipal.userRoles,
          claims: data.clientPrincipal.claims,
        });
        this._devRole.set(null);
      } else {
        this._principal.set(null);
        this._devRole.set(null);
      }
    } catch {
      this._principal.set(null);
      this._devRole.set(null);
    } finally {
      this._loading.set(false);
    }
  }

  /**
   * Development-only identity switch. Production builds ignore the override and
   * always derive the role from the authenticated principal.
   */
  setDevIdentity(userId: string, userDetails: string, role: Role = 'Observer'): void {
    if (!isDevMode()) return;
    this._principal.set({ userId, userDetails, roles: [role] });
    this._devRole.set(role);
    this._loading.set(false);
  }

  /** Test/dev helper for switching roles; ignored in production builds. */
  setCurrentRole(role: Role): void {
    if (!isDevMode()) return;
    this._devRole.set(role);
  }

  signOut(): void {
    this._principal.set(null);
    this._devRole.set(null);
  }
}
