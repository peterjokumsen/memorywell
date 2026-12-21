import { loadRemoteModule } from '@angular-architects/native-federation';
import { Routes } from '@angular/router';
import { authGuard, contributorGuard, ownerGuard, signedInGuard } from '@memorywell/web-lib-auth';
import { LandingPageComponent } from './landing/landing-page.component';
import { RecipientLockedComponent } from './recipient-locked.component';
import { RemoteUnavailableComponent } from './remote-unavailable.component';

function remoteRoutes(remoteName: string) {
  return () =>
    loadRemoteModule(remoteName, './Routes')
      .then((m) => m.routes)
      .catch(() => [
        { path: '', component: RemoteUnavailableComponent, data: { remote: remoteName } },
      ]);
}

export const routes: Routes = [
  { path: '', component: LandingPageComponent },
  {
    path: 'dashboard',
    canActivate: [authGuard],
    loadChildren: remoteRoutes('web-dashboard'),
  },
  {
    path: 'timeline',
    canActivate: [authGuard],
    loadChildren: remoteRoutes('web-timeline'),
  },
  {
    path: 'capture',
    canActivate: [contributorGuard],
    loadChildren: remoteRoutes('web-capture'),
  },
  {
    path: 'chat',
    canActivate: [contributorGuard],
    loadChildren: remoteRoutes('web-chat'),
  },
  {
    path: 'locked',
    canActivate: [signedInGuard],
    component: RecipientLockedComponent,
  },
  {
    path: 'review',
    canActivate: [ownerGuard],
    loadChildren: remoteRoutes('web-review'),
  },
  {
    path: 'admin',
    canActivate: [ownerGuard],
    loadChildren: remoteRoutes('web-admin'),
  },
  {
    path: 'invite',
    loadChildren: remoteRoutes('web-admin-invite-claim'),
  },
  { path: '**', redirectTo: '' },
];
