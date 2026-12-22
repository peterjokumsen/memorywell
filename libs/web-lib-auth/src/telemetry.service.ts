import { Injectable } from '@angular/core';
import { createTraceparent, emitBrowserTelemetry } from '@memorywell/ts-lib-api-client';

const initializedServices = new Set<string>();

/**
 * Shared browser telemetry bootstrap for web-shell and active remotes.
 * Records only service/app lifecycle and sanitized browser errors; request
 * trace context is propagated through the shared API client traceparent header.
 */
export function initBrowserTelemetry(serviceName: string): void {
  if (initializedServices.has(serviceName)) {
    return;
  }
  initializedServices.add(serviceName);
  emitBrowserTelemetry('app.loaded', { service: serviceName });
  if (typeof window !== 'undefined' && typeof window.addEventListener === 'function') {
    window.addEventListener('error', () => {
      emitBrowserTelemetry('browser.error', { service: serviceName });
    });
    window.addEventListener('unhandledrejection', () => {
      emitBrowserTelemetry('browser.unhandled_rejection', { service: serviceName });
    });
  }
}

@Injectable({ providedIn: 'root' })
export class BrowserTelemetryService {
  record(name: string, attributes: Record<string, unknown> = {}): void {
    emitBrowserTelemetry(name, attributes);
  }

  traceparent(): string {
    return createTraceparent();
  }
}
