import { inject } from '@angular/core';
import { CanActivateFn, Router } from '@angular/router';
import { canContribute, isOwnerRole, isRecipientRole } from '@memorywell/ts-lib-domain';
import { AuthService } from './auth.service';

function redirectForUnauthenticatedOrRecipient(auth: AuthService, router: Router) {
  if (!auth.isAuthenticated()) {
    return router.createUrlTree(['/']);
  }
  if (isRecipientRole(auth.currentRole())) {
    return router.createUrlTree(['/locked']);
  }
  return null;
}

export const authGuard: CanActivateFn = () => {
  const auth = inject(AuthService);
  const router = inject(Router);
  return redirectForUnauthenticatedOrRecipient(auth, router) ?? true;
};

export const contributorGuard: CanActivateFn = () => {
  const auth = inject(AuthService);
  const router = inject(Router);
  const redirect = redirectForUnauthenticatedOrRecipient(auth, router);
  if (redirect) return redirect;
  if (canContribute(auth.currentRole())) {
    return true;
  }
  return router.createUrlTree(['/dashboard']);
};

export const ownerGuard: CanActivateFn = () => {
  const auth = inject(AuthService);
  const router = inject(Router);
  const redirect = redirectForUnauthenticatedOrRecipient(auth, router);
  if (redirect) return redirect;
  if (isOwnerRole(auth.currentRole())) {
    return true;
  }
  return router.createUrlTree(['/dashboard']);
};

export const lockedRecipientGuard: CanActivateFn = () => {
  const auth = inject(AuthService);
  const router = inject(Router);
  if (!auth.isAuthenticated()) {
    return router.createUrlTree(['/']);
  }
  if (isRecipientRole(auth.currentRole())) {
    return true;
  }
  return router.createUrlTree(['/dashboard']);
};
