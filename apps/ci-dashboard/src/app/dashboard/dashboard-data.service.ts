import { Injectable } from '@angular/core';
import { validateDashboardReport, type DashboardReport } from './dashboard-report';

export type DashboardLoadResult =
  | { status: 'loaded'; report: DashboardReport }
  | { status: 'missing' }
  | { status: 'error'; error: string };

@Injectable({ providedIn: 'root' })
export class DashboardDataService {
  async load(): Promise<DashboardLoadResult> {
    if (typeof fetch !== 'function') {
      return { status: 'missing' };
    }
    const reportUrl = new URL('./dashboard.json', document.baseURI).toString();
    try {
      const response = await fetch(reportUrl, { cache: 'no-store' });
      if (response.status === 404) {
        return { status: 'missing' };
      }
      if (!response.ok) {
        return {
          status: 'error',
          error: `Could not load CI dashboard report (${response.status}).`,
        };
      }
      const value: unknown = await response.json();
      const result = validateDashboardReport(value);
      if (!result.valid || !result.report) {
        return {
          status: 'error',
          error: `Invalid CI dashboard report: ${result.errors.join('; ')}`,
        };
      }
      return { status: 'loaded', report: result.report };
    } catch (error) {
      return {
        status: 'error',
        error:
          error instanceof Error
            ? `Could not load CI dashboard report: ${error.message}`
            : 'Could not load CI dashboard report.',
      };
    }
  }
}
