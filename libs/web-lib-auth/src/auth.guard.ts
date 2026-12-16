import { inject } from "@angular/core";
import { CanActivateFn, Router } from "@angular/router";
import { isOwnerRole } from "@memorywell/ts-lib-domain";
import { AuthService } from "./auth.service";

export const authGuard: CanActivateFn = () => {
  const auth = inject(AuthService);
  const router = inject(Router);
  if (auth.isAuthenticated()) {
    return true;
  }
  return router.createUrlTree(["/"]);
};

export const ownerGuard: CanActivateFn = () => {
  const auth = inject(AuthService);
  const router = inject(Router);
  if (auth.isAuthenticated() && isOwnerRole(auth.currentRole())) {
    return true;
  }
  return router.createUrlTree(["/dashboard"]);
};
