import '@angular/compiler';
import { Injector, runInInjectionContext } from '@angular/core';
import { Router, type CanActivateFn } from '@angular/router';
import type { Role } from '@memorywell/ts-lib-domain';
import { describe, expect, it, vi } from 'vitest';
import { authGuard, contributorGuard, lockedRecipientGuard, ownerGuard } from './auth.guard';
import { AuthService } from './auth.service';

interface AccessState {
  authenticated: boolean;
  role?: Role;
}

function runGuard(guard: CanActivateFn, state: AccessState): boolean | { commands: unknown[] } {
  const auth = {
    isAuthenticated: () => state.authenticated,
    currentRole: () => state.role,
  };
  const router = {
    createUrlTree: vi.fn((commands: unknown[]) => ({ commands })),
  };
  const injector = Injector.create({
    providers: [
      { provide: AuthService, useValue: auth },
      { provide: Router, useValue: router },
    ],
  });
  return runInInjectionContext(injector, () => guard({} as never, {} as never)) as
    boolean | { commands: unknown[] };
}

describe('web-lib-auth route guards', () => {
  it('lets authenticated non-recipients through authGuard and redirects others', () => {
    expect(runGuard(authGuard, { authenticated: false })).toEqual({ commands: ['/'] });
    expect(runGuard(authGuard, { authenticated: true, role: 'Recipient' })).toEqual({
      commands: ['/locked'],
    });
    expect(runGuard(authGuard, { authenticated: true, role: 'Observer' })).toBe(true);
  });

  it('allows contributors only and redirects observers, guests, and recipients', () => {
    expect(runGuard(contributorGuard, { authenticated: false })).toEqual({ commands: ['/'] });
    expect(runGuard(contributorGuard, { authenticated: true, role: 'Recipient' })).toEqual({
      commands: ['/locked'],
    });
    expect(runGuard(contributorGuard, { authenticated: true, role: 'Observer' })).toEqual({
      commands: ['/dashboard'],
    });
    expect(runGuard(contributorGuard, { authenticated: true, role: 'Full Contributor' })).toBe(
      true,
    );
    expect(runGuard(contributorGuard, { authenticated: true, role: 'Owner' })).toBe(true);
  });

  it('allows owners only and redirects other roles', () => {
    expect(runGuard(ownerGuard, { authenticated: false })).toEqual({ commands: ['/'] });
    expect(runGuard(ownerGuard, { authenticated: true, role: 'Recipient' })).toEqual({
      commands: ['/locked'],
    });
    expect(runGuard(ownerGuard, { authenticated: true, role: 'Full Contributor' })).toEqual({
      commands: ['/dashboard'],
    });
    expect(runGuard(ownerGuard, { authenticated: true, role: 'Observer' })).toEqual({
      commands: ['/dashboard'],
    });
    expect(runGuard(ownerGuard, { authenticated: true, role: 'Owner' })).toBe(true);
  });

  it('allows only locked recipients to open the locked view', () => {
    expect(runGuard(lockedRecipientGuard, { authenticated: false })).toEqual({ commands: ['/'] });
    expect(runGuard(lockedRecipientGuard, { authenticated: true, role: 'Owner' })).toEqual({
      commands: ['/dashboard'],
    });
    expect(runGuard(lockedRecipientGuard, { authenticated: true, role: 'Recipient' })).toBe(true);
  });
});
