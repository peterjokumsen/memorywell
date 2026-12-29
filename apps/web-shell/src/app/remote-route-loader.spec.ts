import type { Routes } from '@angular/router';
import { describe, expect, it, vi } from 'vitest';
import {
  createManifestLoader,
  createRemoteRouteLoader,
  type FederationManifest,
} from './remote-route-loader';
import { RemoteUnavailableComponent } from './remote-unavailable.component';

describe('lazy remote manifest and route loading', () => {
  it('fetches the manifest lazily with fresh caching, validates entries and deduplicates', async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(
        JSON.stringify({
          'web-dashboard': ' https://cdn.example.test/remotes/web-dashboard/remoteEntry.json ',
          ignored: 42,
        }),
        { status: 200, headers: { 'Content-Type': 'application/json' } },
      ),
    );
    const loadManifest = createManifestLoader(fetchMock as unknown as typeof fetch);

    expect(fetchMock).not.toHaveBeenCalled();
    const first = await loadManifest();
    const second = await loadManifest();
    expect(second).toBe(first);
    expect(first).toEqual({
      'web-dashboard': 'https://cdn.example.test/remotes/web-dashboard/remoteEntry.json',
    });
    expect(fetchMock).toHaveBeenCalledTimes(1);
    expect(fetchMock).toHaveBeenCalledWith(
      '/federation.manifest.json',
      expect.objectContaining({ cache: 'no-store', credentials: 'same-origin' }),
    );
  });

  it('rejects failed or malformed manifests and retries on the next navigation', async () => {
    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(new Response('', { status: 503 }))
      .mockResolvedValueOnce(new Response('[]', { status: 200 }));
    const loadManifest = createManifestLoader(fetchMock as unknown as typeof fetch);

    await expect(loadManifest()).rejects.toThrow(/failed \(503\)/);
    await expect(loadManifest()).rejects.toThrow(/JSON object/);
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it('loads the requested remote routes using the manifest remoteEntry URL', async () => {
    const order: string[] = [];
    const routes: Routes = [{ path: '', children: [] }];
    const manifest: FederationManifest = {
      'web-dashboard': 'https://cdn.example.test/remotes/web-dashboard/remoteEntry.json',
    };
    const loader = createRemoteRouteLoader('web-dashboard', {
      ensureHostFederation: async () => {
        order.push('host');
      },
      fetchManifest: async () => manifest,
      loadRemote: async (name, remoteEntry) => {
        order.push(`load:${name}:${remoteEntry}`);
        return { routes };
      },
    });

    await expect(loader()).resolves.toBe(routes);
    expect(order).toEqual([
      'host',
      'load:web-dashboard:https://cdn.example.test/remotes/web-dashboard/remoteEntry.json',
    ]);
  });

  it('returns the safe unavailable route when host or remote loading fails', async () => {
    const warn = vi.fn();
    const error = new Error('remote failed');
    const loader = createRemoteRouteLoader('web-timeline', {
      ensureHostFederation: async () => undefined,
      fetchManifest: async () => ({ 'web-timeline': 'https://cdn.example.test/remoteEntry.json' }),
      loadRemote: async () => {
        throw error;
      },
      warn,
    });

    const result = await loader();
    expect(result).toHaveLength(1);
    expect(result[0]).toMatchObject({
      path: '',
      data: { remote: 'web-timeline' },
    });
    expect(result[0].loadComponent).toBeTypeOf('function');
    await expect(result[0].loadComponent?.()).resolves.toBe(RemoteUnavailableComponent);
    expect(warn).toHaveBeenCalledWith('Failed to load remote module web-timeline', error);
  });

  it('falls back when the host initialization or manifest is unavailable', async () => {
    const loader = createRemoteRouteLoader('web-capture', {
      ensureHostFederation: async () => {
        throw new Error('host unavailable');
      },
      fetchManifest: vi.fn(),
      loadRemote: vi.fn(),
    });
    const result = await loader();
    expect(result[0].loadComponent).toBeTypeOf('function');
    await expect(result[0].loadComponent?.()).resolves.toBe(RemoteUnavailableComponent);

    const missingEntry = createRemoteRouteLoader('web-capture', {
      ensureHostFederation: async () => undefined,
      fetchManifest: async () => ({}),
      loadRemote: vi.fn(),
    });
    const missing = await missingEntry();
    expect(missing[0].loadComponent).toBeTypeOf('function');
    await expect(missing[0].loadComponent?.()).resolves.toBe(RemoteUnavailableComponent);
  });
});
