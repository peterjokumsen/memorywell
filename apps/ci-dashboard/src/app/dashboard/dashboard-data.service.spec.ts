import { afterEach, describe, expect, it, vi } from 'vitest';
import { DashboardDataService } from './dashboard-data.service';
import { GREEN_DASHBOARD_FIXTURE } from './fixtures';

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('DashboardDataService', () => {
  it('loads and validates dashboard.json relative to the report page', async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      ok: true,
      status: 200,
      json: vi.fn().mockResolvedValue(GREEN_DASHBOARD_FIXTURE),
    });
    vi.stubGlobal('fetch', fetchMock);

    const result = await new DashboardDataService().load();

    expect(result.status).toBe('loaded');
    if (result.status === 'loaded') {
      expect(result.report.candidate.sha).toBe(GREEN_DASHBOARD_FIXTURE.candidate.sha);
      expect(result.report.checks).toHaveLength(3);
    }
    expect(fetchMock).toHaveBeenCalledWith(
      expect.stringMatching(/dashboard\.json$/),
      expect.objectContaining({ cache: 'no-store' }),
    );
  });

  it('treats a missing dashboard.json as a legacy report', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: false, status: 404, json: vi.fn() }));
    await expect(new DashboardDataService().load()).resolves.toEqual({ status: 'missing' });
  });

  it('reports HTTP and contract validation failures explicitly', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: false, status: 503, json: vi.fn() }));
    const httpResult = await new DashboardDataService().load();
    expect(httpResult.status).toBe('error');
    if (httpResult.status === 'error') {
      expect(httpResult.error).toContain('503');
    }

    vi.stubGlobal(
      'fetch',
      vi.fn().mockResolvedValue({
        ok: true,
        status: 200,
        json: vi.fn().mockResolvedValue({ ...GREEN_DASHBOARD_FIXTURE, schemaVersion: 99 }),
      }),
    );
    const invalid = await new DashboardDataService().load();
    expect(invalid.status).toBe('error');
    if (invalid.status === 'error') {
      expect(invalid.error).toContain('Invalid CI dashboard report');
    }
  });
});
