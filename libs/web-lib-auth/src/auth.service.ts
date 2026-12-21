import { Injectable, computed, signal } from '@angular/core';
import type { Role } from '@memorywell/ts-lib-domain';

export interface AuthPrincipal {
  userId: string;
  userDetails: string;
  roles?: string[];
}

@Injectable({ providedIn: 'root' })
export class AuthService {
  private readonly _principal = signal<AuthPrincipal | null>(null);
  private readonly _loading = signal<boolean>(true);
  private readonly _devRole = signal<Role>('Owner');

  readonly principal = this._principal.asReadonly();
  readonly loading = this._loading.asReadonly();
  readonly isAuthenticated = computed(() => this._principal() !== null);
  readonly currentRole = this._devRole.asReadonly();
  readonly isOwner = computed(() => this._devRole() === 'Owner');

  async loadSession(fetchImpl: typeof fetch = fetch): Promise<void> {
    this._loading.set(true);
    try {
      const response = await fetchImpl('/.auth/me', { credentials: 'include' });
      if (!response.ok) {
        this._principal.set(null);
        return;
      }
      const data = (await response.json()) as {
        clientPrincipal?: { userId: string; userDetails?: string; userRoles?: string[] };
      } | null;
      if (data?.clientPrincipal) {
        this._principal.set({
          userId: data.clientPrincipal.userId,
          userDetails: data.clientPrincipal.userDetails ?? data.clientPrincipal.userId,
          roles: data.clientPrincipal.userRoles,
        });
      } else {
        this._principal.set(null);
      }
    } catch {
      this._principal.set(null);
    } finally {
      this._loading.set(false);
    }
  }

  setDevIdentity(userId: string, userDetails: string, role: Role = 'Owner'): void {
    this._principal.set({ userId, userDetails, roles: [role] });
    this._devRole.set(role);
    this._loading.set(false);
  }

  setCurrentRole(role: Role): void {
    this._devRole.set(role);
  }

  signOut(): void {
    this._principal.set(null);
  }
}
