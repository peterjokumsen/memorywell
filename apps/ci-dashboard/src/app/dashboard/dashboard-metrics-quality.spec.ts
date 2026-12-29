import { TestBed } from '@angular/core/testing';
import { describe, expect, it } from 'vitest';
import { DashboardNxComponent } from './dashboard-nx.component';
import { DashboardQualityComponent } from './dashboard-quality.component';
import type { DashboardReport } from './dashboard-report';
import {
  FAILED_DASHBOARD_FIXTURE,
  GREEN_DASHBOARD_FIXTURE,
  PARTIAL_DASHBOARD_FIXTURE,
  makeDashboardFixture,
} from './fixtures';

async function renderNx(report: DashboardReport) {
  TestBed.resetTestingModule();
  await TestBed.configureTestingModule({ imports: [DashboardNxComponent] }).compileComponents();
  const fixture = TestBed.createComponent(DashboardNxComponent);
  fixture.componentRef.setInput('report', report);
  fixture.detectChanges();
  return fixture;
}

async function renderQuality(report: DashboardReport) {
  TestBed.resetTestingModule();
  await TestBed.configureTestingModule({
    imports: [DashboardQualityComponent],
  }).compileComponents();
  const fixture = TestBed.createComponent(DashboardQualityComponent);
  fixture.componentRef.setInput('report', report);
  fixture.detectChanges();
  return fixture;
}

describe('DashboardNxComponent', () => {
  it('renders exact task/cache/critical-path evidence and metric denominator', async () => {
    const fixture = await renderNx(GREEN_DASHBOARD_FIXTURE);
    const element = fixture.nativeElement as HTMLElement;
    expect(element.textContent).toContain('69 total tasks');
    expect(element.textContent).toContain('7 remote hits');
    expect(element.textContent).toContain('60 misses');
    expect(element.textContent).toContain('10.45% of 67 cacheable observed tasks');
    expect(element.textContent).toContain('web-integrations:build');
    expect(element.textContent).toContain('15.4s');
    expect(element.textContent).toContain('Span 3m 0s');
    expect(element.textContent).toContain('estimated credits');
    expect(element.textContent).not.toContain('510 measured credits');
  });

  it('shows failed tasks and unavailable rather than fabricated zero metrics', async () => {
    const failed = await renderNx(FAILED_DASHBOARD_FIXTURE);
    const failedElement = failed.nativeElement as HTMLElement;
    expect(failedElement.textContent).toContain('Failed tasks');
    expect(failedElement.textContent).toContain('web-dashboard:test:coverage');

    const unavailable = makeDashboardFixture({
      nx: {
        status: 'unavailable',
        aggregate: {
          total: null,
          passed: null,
          failed: null,
          skipped: null,
          cancelled: null,
          unknown: null,
          localCacheHits: null,
          remoteCacheHits: null,
          cacheMisses: null,
          nonCacheable: null,
          unknownCache: null,
          cacheableObserved: null,
          cacheHitRatePercent: null,
          tasksAvailable: false,
          availableInvocations: 0,
          unavailableInvocations: 1,
        },
        invocations: [],
        slowestTasks: [],
        failedTasks: [],
        byProject: [],
        byTarget: [],
      },
    });
    const missing = await renderNx(unavailable);
    const missingElement = missing.nativeElement as HTMLElement;
    expect(missingElement.textContent).toContain('Task and cache measurements are unavailable');
    expect(missingElement.textContent).not.toContain('0 total tasks');
  });

  it('renders partial invocation metadata explicitly', async () => {
    const fixture = await renderNx(PARTIAL_DASHBOARD_FIXTURE);
    expect((fixture.nativeElement as HTMLElement).textContent).toContain(
      'Incompatible or partial data flagged',
    );
  });
});

describe('DashboardQualityComponent', () => {
  it('renders tests, coverage, exact Sonar and comparable visual counts', async () => {
    const fixture = await renderQuality(GREEN_DASHBOARD_FIXTURE);
    const element = fixture.nativeElement as HTMLElement;
    expect(element.textContent).toContain('Web E2E tests');
    expect(element.textContent).toContain('199');
    expect(element.textContent).toContain('web-dashboard');
    expect(element.textContent).toContain('not-collected');
    expect(element.textContent).toContain('Lines 45.12%');
    expect(element.textContent).toContain('OK');
    expect(element.textContent).toContain(GREEN_DASHBOARD_FIXTURE.sonar.analysisId);
    expect(element.textContent).toContain('38 changed');
    expect(element.querySelector('a[href*="sonarcloud.io"]')).not.toBeNull();
  });

  it('does not show visual diff counts when the baseline is unavailable', async () => {
    const fixture = await renderQuality(PARTIAL_DASHBOARD_FIXTURE);
    const element = fixture.nativeElement as HTMLElement;
    expect(element.textContent).toContain('unavailable — no valid comparable baseline');
    expect(element.textContent).not.toContain('38 changed');
  });

  it('opens the existing screenshot gallery section on request', async () => {
    const fixture = await renderQuality(GREEN_DASHBOARD_FIXTURE);
    let opened = 0;
    fixture.componentInstance.openScreenshots.subscribe(() => {
      opened += 1;
    });
    const button = Array.from(
      (fixture.nativeElement as HTMLElement).querySelectorAll<HTMLButtonElement>('button'),
    ).find((item) => item.textContent?.includes('Open screenshot gallery section'));
    button!.click();
    expect(opened).toBe(1);
  });

  it('keeps unavailable/missing quality evidence explicit', async () => {
    const fixture = await renderQuality(
      makeDashboardFixture({
        coverage: { status: 'not-applicable', reason: 'No affected coverage reports.', groups: [] },
        tests: [],
        sonar: { status: 'not-applicable', gateStatus: '', reason: 'Main Sonar runs separately.' },
      }),
    );
    const element = fixture.nativeElement as HTMLElement;
    expect(element.textContent).toContain('not-applicable');
    expect(element.textContent).toContain('No structured test records were published');
    expect(element.textContent).toContain('No coverage groups were published');
    expect(element.textContent).toContain('Main Sonar runs separately');
  });
});
