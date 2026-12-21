import { inject } from '@angular/core';
import { CanActivateFn, Router } from '@angular/router';
import { canContribute, isOwnerRole } from '@memorywell/ts-lib-domain';
import { AuthService } from './auth.service';

function blockedRoute(auth: AuthService, router: Router) {
  if (!auth.isAuthenticated()) {
    return router.createUrlTree(['/']);
  }
  if (auth.currentRole() === 'Recipient') {
    return router.createUrlTree(['/locked']);
  }
  return null;
}

export const authGuard: CanActivateFn = () => {
  const auth = inject(AuthService);
  const router = inject(Router);
  return blockedRoute(auth, router) ?? true;
};

export const signedInGuard: CanActivateFn = () => {
  const auth = inject(AuthService);
  const router = inject(Router);
  return auth.isAuthenticated() ? true : router.createUrlTree(['/']);
};

export const contributorGuard: CanActivateFn = () => {
  const auth = inject(AuthService);
  const router = inject(Router);
  const blocked = blockedRoute(auth, router);
  if (blocked) {
    return blocked;
  }
  return canContribute(auth.currentRole()) ? true : router.createUrlTree(['/dashboard']);
};

export const ownerGuard: CanActivateFn = () => {
  const auth = inject(AuthService);
  const router = inject(Router);
  const blocked = blockedRoute(auth, router);
  if (blocked) {
    return blocked;
  }
  return isOwnerRole(auth.currentRole()) ? true : router.createUrlTree(['/dashboard']);
};
