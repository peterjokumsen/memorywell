import { loadRemoteModule } from '@angular-architects/native-federation';
import { Routes } from '@angular/router';
import {
  authGuard,
  contributorGuard,
  lockedRecipientGuard,
  ownerGuard,
} from '@memorywell/web-lib-auth';
import { ensureHostFederation } from '../federation';
import { LandingPageComponent } from './landing/landing-page.component';
import { createManifestLoader, createRemoteRouteLoader } from './remote-route-loader';

const fetchManifest = createManifestLoader();

async function loadRemote(remoteName: string, remoteEntry: string) {
  const loaded = (await loadRemoteModule({
    remoteName,
    remoteEntry,
    exposedModule: './Routes',
  })) as { routes: Routes };
  return { routes: loaded.routes };
}

function remoteRoutes(remoteName: string) {
  return createRemoteRouteLoader(remoteName, {
    ensureHostFederation,
    fetchManifest,
    loadRemote,
  });
}

export const routes: Routes = [
  { path: '', component: LandingPageComponent },
  {
    path: 'locked',
    canActivate: [lockedRecipientGuard],
    loadComponent: () =>
      import('./locked-recipient/locked-recipient.component').then(
        (module) => module.LockedRecipientComponent,
      ),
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
    path: 'integrations',
    canActivate: [contributorGuard],
    loadChildren: remoteRoutes('web-integrations'),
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
