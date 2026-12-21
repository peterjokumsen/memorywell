import { ComponentFixture, TestBed } from '@angular/core/testing';
import { describe, expect, it, vi } from 'vitest';
import { AppComponent } from './app.component';
import { summarizeEntries, type ScreenshotManifest } from './manifest';
import { ReportDataService } from './report-data.service';

const entries = [
  {
    platform: 'web' as const,
    app: 'web-dashboard',
    device: 'desktop-chrome',
    state: 'populated',
    status: 'changed' as const,
    images: {
      current: 'images/current/web-dashboard/desktop-chrome/populated.png',
      previous: 'images/previous/web-dashboard/desktop-chrome/populated.png',
      diff: 'images/diff/web-dashboard/desktop-chrome/populated.png',
    },
    diffPixels: 25,
    comparisonPixels: 100,
  },
  {
    platform: 'web' as const,
    app: 'web-shell',
    device: 'desktop-chrome',
    state: 'ready',
    status: 'unchanged' as const,
    images: { current: 'images/current/web-shell/desktop-chrome/ready.png' },
  },
  {
    platform: 'mobile' as const,
    app: 'mobile-app',
    device: 'iphone-15',
    state: 'ready',
    status: 'new' as const,
    images: { current: 'images/current/mobile-app/iphone-15/ready.png' },
  },
];

function makeManifest(): ScreenshotManifest {
  return {
    schemaVersion: 1,
    generatedAt: '2026-12-21T12:00:00Z',
    baseline: { label: 'nightly baseline' },
    summary: summarizeEntries(entries),
    entries,
  };
}

async function render(
  load: () => Promise<ScreenshotManifest>,
): Promise<ComponentFixture<AppComponent>> {
  await TestBed.configureTestingModule({
    imports: [AppComponent],
    providers: [{ provide: ReportDataService, useValue: { load: vi.fn(load) } }],
  }).compileComponents();
  const fixture = TestBed.createComponent(AppComponent);
  fixture.detectChanges();
  await fixture.whenStable();
  fixture.detectChanges();
  return fixture;
}

describe('AppComponent', () => {
  it('renders summary, groups, status badges, and changed side-by-side images', async () => {
    const fixture = await render(async () => makeManifest());
    const element = fixture.nativeElement as HTMLElement;

    expect(element.querySelector('h1')?.textContent).toContain('Screenshot report');
    expect(element.textContent).toContain('nightly baseline');
    expect(element.textContent).toContain('web-dashboard');
    expect(element.textContent).toContain('mobile-app');
    expect(element.querySelectorAll('.entry-card')).toHaveLength(3);
    expect(element.querySelector('[data-status="changed"] .status-badge')?.textContent).toContain(
      'changed',
    );

    const changedCard = element.querySelector('[data-status="changed"]');
    expect(changedCard?.querySelectorAll('.compare-figure')).toHaveLength(3);
    expect(changedCard?.textContent).toContain('Previous');
    expect(changedCard?.textContent).toContain('Current');
    expect(changedCard?.textContent).toContain('Pixel diff');
    expect(changedCard?.textContent).toContain('25 changed pixels (25.00%)');
    expect(element.querySelector('[data-status="unchanged"] .image-button img')).not.toBeNull();
  });

  it('filters by platform and status including changed/new/removed only', async () => {
    const fixture = await render(async () => makeManifest());
    const element = fixture.nativeElement as HTMLElement;

    const platformSelect = element.querySelector<HTMLSelectElement>(
      '[data-testid="filter-platform"]',
    );
    expect(platformSelect).not.toBeNull();
    platformSelect!.value = 'mobile';
    platformSelect!.dispatchEvent(new Event('change'));
    fixture.detectChanges();

    expect(element.querySelectorAll('.entry-card')).toHaveLength(1);
    expect(element.querySelector('.report-group')?.textContent).toContain('mobile-app');

    fixture.componentInstance.resetFilters();
    fixture.detectChanges();
    const statusSelect = element.querySelector<HTMLSelectElement>('[data-testid="filter-status"]');
    statusSelect!.value = 'attention';
    statusSelect!.dispatchEvent(new Event('change'));
    fixture.detectChanges();

    expect(element.querySelectorAll('.entry-card')).toHaveLength(2);
    expect(element.querySelector('[data-status="unchanged"]')).toBeNull();
    expect(element.textContent).toContain('Showing 2 of 3 screenshots');
  });

  it('opens a full-size image view and closes it', async () => {
    const fixture = await render(async () => makeManifest());
    const element = fixture.nativeElement as HTMLElement;

    const thumbnail = element.querySelector<HTMLButtonElement>(
      '[data-status="unchanged"] .image-button',
    );
    expect(thumbnail).not.toBeNull();
    thumbnail!.click();
    fixture.detectChanges();

    const lightbox = element.querySelector('[data-testid="lightbox"]');
    expect(lightbox).not.toBeNull();
    expect(lightbox?.querySelector('img')?.getAttribute('src')).toBe(
      'images/current/web-shell/desktop-chrome/ready.png',
    );

    lightbox?.querySelector<HTMLButtonElement>('.lightbox-header button')?.click();
    fixture.detectChanges();
    expect(element.querySelector('[data-testid="lightbox"]')).toBeNull();
  });

  it('shows an error when the manifest cannot be loaded', async () => {
    const fixture = await render(async () => {
      throw new Error('manifest missing');
    });
    const element = fixture.nativeElement as HTMLElement;

    expect(element.querySelector('[role="alert"]')?.textContent).toContain('manifest missing');
  });
});
