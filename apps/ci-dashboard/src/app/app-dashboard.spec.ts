import { TestBed } from '@angular/core/testing';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { AppComponent } from './app.component';
import { DashboardDataService } from './dashboard/dashboard-data.service';
import { GREEN_DASHBOARD_FIXTURE, NO_SCREENSHOT_DASHBOARD_FIXTURE } from './dashboard/fixtures';
import { summarizeEntries, type ScreenshotManifest } from './manifest';
import { ReportDataService } from './report-data.service';

const manifest: ScreenshotManifest = {
  schemaVersion: 1,
  generatedAt: '2026-12-25T10:00:00Z',
  baseline: { label: 'nightly baseline' },
  summary: summarizeEntries([
    {
      platform: 'web',
      app: 'web-dashboard',
      device: 'desktop-chrome',
      state: 'populated',
      status: 'unchanged',
      images: { current: 'images/current/web-dashboard/desktop-chrome/populated.png' },
    },
  ]),
  entries: [
    {
      platform: 'web',
      app: 'web-dashboard',
      device: 'desktop-chrome',
      state: 'populated',
      status: 'unchanged',
      images: { current: 'images/current/web-dashboard/desktop-chrome/populated.png' },
    },
  ],
};

async function render(
  dashboardResult: Awaited<ReturnType<DashboardDataService['load']>>,
  manifestLoad: () => Promise<ScreenshotManifest> = async () => manifest,
) {
  TestBed.resetTestingModule();
  await TestBed.configureTestingModule({
    imports: [AppComponent],
    providers: [
      { provide: ReportDataService, useValue: { load: vi.fn(manifestLoad) } },
      { provide: DashboardDataService, useValue: { load: vi.fn(async () => dashboardResult) } },
    ],
  }).compileComponents();
  const fixture = TestBed.createComponent(AppComponent);
  fixture.detectChanges();
  await fixture.whenStable();
  fixture.detectChanges();
  return fixture;
}

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('AppComponent dashboard integration', () => {
  it('defaults to the structured overview and preserves the existing screenshot gallery', async () => {
    const fixture = await render({ status: 'loaded', report: GREEN_DASHBOARD_FIXTURE });
    const element = fixture.nativeElement as HTMLElement;

    expect(element.querySelector('#dashboard-overview-title')?.textContent).toContain('Overview');
    expect(
      element.querySelector('[data-testid="nav-overview"]')?.getAttribute('aria-current'),
    ).toBe('page');

    element.querySelector<HTMLButtonElement>('[data-testid="nav-screenshots"]')!.click();
    fixture.detectChanges();
    expect(element.querySelector('.entry-card')).not.toBeNull();
    expect(element.textContent).toContain('Showing 1 of 1 screenshots');
    expect(element.querySelectorAll('[data-testid^="report-theme-"]')).toHaveLength(3);

    element.querySelector<HTMLButtonElement>('[data-testid="nav-quality"]')!.click();
    fixture.detectChanges();
    expect(element.textContent).toContain('Tests, coverage, Sonar and visual evidence');
    const openGallery = Array.from(element.querySelectorAll<HTMLButtonElement>('button')).find(
      (button) => button.textContent?.includes('Open screenshot gallery section'),
    );
    openGallery!.click();
    fixture.detectChanges();
    expect(element.querySelector('.entry-card')).not.toBeNull();
  });

  it('renders dashboard-only reports while keeping screenshots explicitly unavailable', async () => {
    const fixture = await render(
      { status: 'loaded', report: NO_SCREENSHOT_DASHBOARD_FIXTURE },
      async () => {
        throw new Error('Could not load screenshot manifest (404).');
      },
    );
    const element = fixture.nativeElement as HTMLElement;
    expect(element.querySelector('#dashboard-overview-title')).not.toBeNull();

    element.querySelector<HTMLButtonElement>('[data-testid="nav-screenshots"]')!.click();
    fixture.detectChanges();
    expect(element.textContent).toContain('Screenshots are not available for this report');
    expect(element.textContent).not.toContain('Capture failed');
  });

  it('keeps legacy manifests on screenshots and shows explicit dashboard unavailability', async () => {
    const fixture = await render({ status: 'missing' });
    const element = fixture.nativeElement as HTMLElement;
    expect(element.querySelector('.entry-card')).not.toBeNull();

    element.querySelector<HTMLButtonElement>('[data-testid="nav-overview"]')!.click();
    fixture.detectChanges();
    expect(element.textContent).toContain('Structured CI dashboard report unavailable');
  });

  it('reports invalid dashboard data separately without hiding the legacy screenshot report', async () => {
    const fixture = await render({
      status: 'error',
      error: 'Invalid CI dashboard report: schemaVersion',
    });
    const element = fixture.nativeElement as HTMLElement;
    expect(element.querySelector('.entry-card')).not.toBeNull();
    element.querySelector<HTMLButtonElement>('[data-testid="nav-overview"]')!.click();
    fixture.detectChanges();
    expect(element.querySelector('[role="alert"]')?.textContent).toContain(
      'Invalid CI dashboard report',
    );
  });
});
