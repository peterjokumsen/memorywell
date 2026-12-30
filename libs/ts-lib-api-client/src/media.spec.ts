import { afterEach, describe, expect, it, vi } from 'vitest';
import {
  clearMediaObjectUrls,
  mediaApiPath,
  resolveAuthenticatedMediaUrl,
  setDefaultRequestHeadersProvider,
} from './index';

describe('authenticated media resolution', () => {
  afterEach(() => {
    clearMediaObjectUrls();
    setDefaultRequestHeadersProvider(null);
    vi.unstubAllGlobals();
  });

  it('normalizes API media paths from relative and absolute references', () => {
    expect(mediaApiPath('/api/media/m1?kind=voice')).toBe('/api/media/m1?kind=voice');
    expect(mediaApiPath('https://api.example/api/media/m1?kind=photo&variant=display')).toBe(
      '/api/media/m1?kind=photo&variant=display',
    );
    expect(mediaApiPath('photos/legacy.png')).toBe('photos/legacy.png');
  });

  it('fetches private media with bearer headers and returns cached blob URLs', async () => {
    setDefaultRequestHeadersProvider(() => ({ Authorization: 'Bearer session-token' }));
    const urlRuntime = URL as unknown as {
      createObjectURL: () => string;
      revokeObjectURL: () => void;
    };
    urlRuntime.createObjectURL = vi.fn(() => 'blob:private-media');
    urlRuntime.revokeObjectURL = vi.fn();
    const fetchMock = vi.fn(
      async () =>
        new Response(new Blob(['photo']), {
          status: 200,
          headers: { 'Content-Type': 'image/jpeg' },
        }),
    );
    vi.stubGlobal('fetch', fetchMock);
    const first = await resolveAuthenticatedMediaUrl('/api/media/m1?kind=photo&variant=display');
    const second = await resolveAuthenticatedMediaUrl('/api/media/m1?kind=photo&variant=display');
    expect(first).toBe('blob:private-media');
    expect(second).toBe(first);
    expect(fetchMock).toHaveBeenCalledTimes(1);
    const [path, init] = fetchMock.mock.calls[0] as [string, RequestInit];
    expect(path).toBe('/api/media/m1?kind=photo&variant=display');
    expect((init.headers as Record<string, string>)['Authorization']).toBe('Bearer session-token');
    expect(path).not.toContain('session-token');
    clearMediaObjectUrls();
    expect(urlRuntime.revokeObjectURL).toHaveBeenCalledWith('blob:private-media');
  });

  it('fails closed on denied media, revokes on clear and leaves non-API assets untouched', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => new Response('{}', { status: 403 })),
    );
    expect(await resolveAuthenticatedMediaUrl('/api/media/m1?kind=voice')).toBeNull();
    expect(await resolveAuthenticatedMediaUrl('photos/synthetic.png')).toBe('photos/synthetic.png');
    expect(await resolveAuthenticatedMediaUrl('')).toBeNull();
    expect(await resolveAuthenticatedMediaUrl(undefined)).toBeNull();
  });
});
