import { inject } from '@angular/core';
import { CanActivateFn, Router, UrlTree } from '@angular/router';
import { canContribute, isOwnerRole, isRecipientRole } from '@memorywell/ts-lib-domain';
import { AuthService } from './auth.service';

export type ProtectedRouteKind = 'auth' | 'contributor' | 'owner' | 'locked';

type AccessState = Pick<AuthService, 'isAuthenticated' | 'currentRole'>;

function redirectForUnauthenticatedOrRecipient(auth: AccessState): string | null {
  if (!auth.isAuthenticated()) return '/';
  if (isRecipientRole(auth.currentRole())) return '/locked';
  return null;
}

/**
 * Returns the owning route path segment for protected application routes, or
 * null for public routes such as landing and invite claim.
 */
export function routeGuardKindForPath(url: string): ProtectedRouteKind | null {
  const path = url.split(/[?#]/, 1)[0] ?? '';
  const segment = path.split('/').find((part) => part.length > 0);
  switch (segment) {
    case 'locked':
      return 'locked';
    case 'dashboard':
    case 'timeline':
      return 'auth';
    case 'capture':
    case 'integrations':
      return 'contributor';
    case 'review':
    case 'admin':
      return 'owner';
    default:
      return null;
  }
}

/**
 * Pure route-access decision shared by route guards and shell revalidation so
 * already-mounted routes react to session/role changes.
 */
export function redirectForRouteGuard(auth: AccessState, kind: ProtectedRouteKind): string | null {
  if (kind === 'locked') {
    if (!auth.isAuthenticated()) return '/';
    return isRecipientRole(auth.currentRole()) ? null : '/dashboard';
  }
  const base = redirectForUnauthenticatedOrRecipient(auth);
  if (base) return base;
  if (kind === 'auth') return null;
  if (kind === 'contributor') {
    return canContribute(auth.currentRole()) ? null : '/dashboard';
  }
  return isOwnerRole(auth.currentRole()) ? null : '/dashboard';
}

function decideGuard(
  auth: AuthService,
  router: Router,
  kind: ProtectedRouteKind,
): boolean | UrlTree {
  const redirect = redirectForRouteGuard(auth, kind);
  return redirect ? router.createUrlTree([redirect]) : true;
}

function runGuard(kind: ProtectedRouteKind): boolean | UrlTree | Promise<boolean | UrlTree> {
  const auth = inject(AuthService);
  const router = inject(Router);
  if (auth.state() === 'loading') {
    return auth.ensureSessionLoaded().then(() => decideGuard(auth, router, kind));
  }
  return decideGuard(auth, router, kind);
}

export const authGuard: CanActivateFn = () => runGuard('auth');

export const contributorGuard: CanActivateFn = () => runGuard('contributor');

export const ownerGuard: CanActivateFn = () => runGuard('owner');

export const lockedRecipientGuard: CanActivateFn = () => runGuard('locked');
