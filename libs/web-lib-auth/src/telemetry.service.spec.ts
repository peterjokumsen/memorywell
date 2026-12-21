import { afterEach, describe, expect, it, vi } from 'vitest';
import { BrowserTelemetryService, initBrowserTelemetry } from './telemetry.service';

describe('browser telemetry', () => {
  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it('initializes each app once and records sanitized events', () => {
    const queue: Array<{ name: string; attributes: Record<string, unknown> }> = [];
    const listeners: string[] = [];
    vi.stubGlobal('window', {
      __MEMWELL_TELEMETRY__: queue,
      addEventListener: (name: string) => listeners.push(name),
    });

    initBrowserTelemetry('web-dashboard');
    initBrowserTelemetry('web-dashboard');

    expect(queue).toHaveLength(1);
    expect(queue[0]).toMatchObject({
      name: 'app.loaded',
      attributes: { service: 'web-dashboard' },
    });
    expect(listeners).toEqual(['error', 'unhandledrejection']);

    const service = new BrowserTelemetryService();
    expect(service.traceparent()).toMatch(/^00-[0-9a-f]{32}-[0-9a-f]{16}-01$/);
    service.record('review.opened', { service: 'web-dashboard', prompt: 'hidden', count: 2 });
    expect(queue[1].attributes).toEqual({ service: 'web-dashboard', count: 2 });
  });
});
