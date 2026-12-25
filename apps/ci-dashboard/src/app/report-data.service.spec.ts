import { afterEach, describe, expect, it, vi } from 'vitest';
import { validateManifest } from './manifest';
import { ReportDataService } from './report-data.service';

const manifest = {
  schemaVersion: 1,
  generatedAt: '2026-12-21T12:00:00Z',
  baseline: { label: 'nightly' },
  summary: { changed: 0, new: 0, removed: 0, unchanged: 1, total: 1 },
  entries: [
    {
      platform: 'web',
      app: 'web-shell',
      device: 'desktop-chrome',
      state: 'ready',
      status: 'unchanged',
      images: { current: 'images/current/web-shell/desktop-chrome/ready.png' },
    },
  ],
};

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('ReportDataService', () => {
  it('loads and validates the manifest relative to the page', async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      json: vi.fn().mockResolvedValue(manifest),
    });
    vi.stubGlobal('fetch', fetchMock);

    const loaded = await new ReportDataService().load();

    expect(loaded.entries).toHaveLength(1);
    expect(fetchMock).toHaveBeenCalledWith(
      expect.stringMatching(/manifest\.json$/),
      expect.objectContaining({ cache: 'no-store' }),
    );
  });

  it('reports HTTP and validation failures', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: false, status: 404, json: vi.fn() }));
    await expect(new ReportDataService().load()).rejects.toThrow(
      'Could not load screenshot manifest (404)',
    );

    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue({
        ok: true,
        status: 200,
        json: vi.fn().mockResolvedValue({ ...manifest, schemaVersion: 2 }),
      }),
    );
    await expect(new ReportDataService().load()).rejects.toThrow('Invalid screenshot manifest');
  });

  it('validates the shared manifest fixture', () => {
    expect(validateManifest(manifest).valid).toBe(true);
  });
});
