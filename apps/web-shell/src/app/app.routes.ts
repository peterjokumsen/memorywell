import { loadRemoteModule } from '@angular-architects/native-federation';
import { Routes } from '@angular/router';
import {
  authGuard,
  contributorGuard,
  lockedRecipientGuard,
  ownerGuard,
} from '@memorywell/web-lib-auth';
import { LandingPageComponent } from './landing/landing-page.component';
import { LockedRecipientComponent } from './locked-recipient/locked-recipient.component';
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
    path: 'locked',
    canActivate: [lockedRecipientGuard],
    component: LockedRecipientComponent,
  },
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
