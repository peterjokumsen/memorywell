import type { Routes } from '@angular/router';

export interface RemoteModule {
  routes: Routes;
}

export type FederationManifest = Record<string, string>;

export interface RemoteRouteDependencies {
  ensureHostFederation(): Promise<void>;
  fetchManifest(): Promise<FederationManifest>;
  loadRemote(remoteName: string, remoteEntry: string): Promise<RemoteModule>;
  warn?: (message: string, error: unknown) => void;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function parseManifestPayload(payload: unknown): FederationManifest {
  if (!isRecord(payload)) {
    throw new Error('Federation manifest must be a JSON object');
  }
  const manifest: FederationManifest = {};
  for (const [name, value] of Object.entries(payload)) {
    if (typeof value === 'string' && value.trim().length > 0) {
      manifest[name] = value.trim();
    }
  }
  return manifest;
}

/**
 * Fetches the federation manifest lazily with fresh HTTP caching, validates
 * remote URL entries and retries after a failed request without repeating
 * successful fetches within the current page session.
 */
export function createManifestLoader(
  fetchImpl: typeof fetch = fetch,
  manifestUrl = '/federation.manifest.json',
): () => Promise<FederationManifest> {
  let pending: Promise<FederationManifest> | null = null;
  return () => {
    if (pending) return pending;
    pending = fetchImpl(manifestUrl, {
      cache: 'no-store',
      credentials: 'same-origin',
      headers: { Accept: 'application/json' },
    })
      .then(async (response) => {
        if (!response.ok) {
          throw new Error(`Federation manifest request failed (${response.status})`);
        }
        return parseManifestPayload(await response.json());
      })
      .catch((error: unknown) => {
        pending = null;
        throw error;
      });
    return pending;
  };
}

export function createRemoteRouteLoader(
  remoteName: string,
  dependencies: RemoteRouteDependencies,
): () => Promise<Routes> {
  return async () => {
    try {
      await dependencies.ensureHostFederation();
      const manifest = await dependencies.fetchManifest();
      const remoteEntry = manifest[remoteName];
      if (!remoteEntry) {
        throw new Error(`Remote ${remoteName} is missing from the federation manifest`);
      }
      const loaded = await dependencies.loadRemote(remoteName, remoteEntry);
      return loaded.routes;
    } catch (error) {
      dependencies.warn?.(`Failed to load remote module ${remoteName}`, error);
      return [
        {
          path: '',
          loadComponent: () =>
            import('./remote-unavailable.component').then(
              (module) => module.RemoteUnavailableComponent,
            ),
          data: { remote: remoteName },
        },
      ];
    }
  };
}
