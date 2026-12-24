import { ComponentFixture, TestBed } from '@angular/core/testing';
import { afterEach, describe, expect, it } from 'vitest';
import type { ScreenshotManifestEntry } from './manifest';
import type { MatrixGroup } from './report-matrix';
import { ReportMatrixComponent } from './report-matrix.component';

const entry: ScreenshotManifestEntry = {
  platform: 'web',
  app: 'web-dashboard',
  device: 'desktop-chrome',
  state: 'populated',
  status: 'changed',
  images: {
    current: 'images/current/web-dashboard/desktop-chrome/populated.png',
    previous: 'images/previous/web-dashboard/desktop-chrome/populated.png',
    diff: 'images/diff/web-dashboard/desktop-chrome/populated.png',
  },
  diffPixels: 25,
  comparisonPixels: 100,
};

const groups: MatrixGroup[] = [
  {
    platform: 'web',
    app: 'web-dashboard',
    devices: ['desktop-chrome', 'pixel-7'],
    rows: [
      {
        state: 'populated',
        theme: 'light',
        cells: [
          {
            key: 'web/web-dashboard/populated/desktop-chrome',
            device: 'desktop-chrome',
            state: 'populated',
            outcome: 'changed',
            label: 'Changed',
            cssClass: 'status-changed',
            entry,
          },
          {
            key: 'web/web-dashboard/populated/pixel-7',
            device: 'pixel-7',
            state: 'populated',
            outcome: 'expected-missing',
            label: 'Missing',
            cssClass: 'matrix-status-missing',
            entry: null,
          },
        ],
      },
      {
        state: 'populated-dark',
        theme: 'dark',
        cells: [
          {
            key: 'web/web-dashboard/populated-dark/desktop-chrome',
            device: 'desktop-chrome',
            state: 'populated-dark',
            outcome: 'not-applicable',
            label: 'N/A',
            cssClass: 'matrix-status-not-applicable',
            entry: null,
          },
          {
            key: 'web/web-dashboard/populated-dark/pixel-7',
            device: 'pixel-7',
            state: 'populated-dark',
            outcome: 'not-run',
            label: 'Not run',
            cssClass: 'matrix-status-not-run',
            entry: null,
          },
        ],
      },
    ],
  },
];

async function render(
  collapsed = new Set<string>(),
): Promise<ComponentFixture<ReportMatrixComponent>> {
  await TestBed.configureTestingModule({ imports: [ReportMatrixComponent] }).compileComponents();
  const fixture = TestBed.createComponent(ReportMatrixComponent);
  fixture.componentRef.setInput('groups', groups);
  fixture.componentRef.setInput('collapsedGroups', collapsed);
  fixture.detectChanges();
  return fixture;
}

afterEach(() => TestBed.resetTestingModule());

describe('ReportMatrixComponent', () => {
  it('renders headers, themes, statuses and exact-cell open events', async () => {
    const fixture = await render();
    const element = fixture.nativeElement as HTMLElement;
    const headers = Array.from(element.querySelectorAll('.matrix-table thead th')).map((header) =>
      header.textContent?.trim(),
    );
    expect(headers).toEqual(['State', 'desktop-chrome', 'pixel-7']);
    expect(element.textContent).toContain('populated-dark');
    expect(element.textContent).toContain('dark');
    expect(element.querySelector('.matrix-status-missing')?.textContent).toContain('Missing');
    expect(element.querySelector('.matrix-status-not-run')?.textContent).toContain('Not run');
    expect(element.querySelectorAll('button.matrix-cell')).toHaveLength(1);
    expect(element.querySelector('button.matrix-cell')?.getAttribute('aria-label')).toContain(
      'Open populated on desktop-chrome (Changed)',
    );

    const opened: ScreenshotManifestEntry[] = [];
    fixture.componentInstance.openEntry.subscribe((candidate) => opened.push(candidate));
    element.querySelector<HTMLButtonElement>('button.matrix-cell')!.click();
    expect(opened).toEqual([entry]);
  });

  it('collapses groups accessibly and emits toggle events', async () => {
    const fixture = await render(new Set(['web/web-dashboard']));
    const element = fixture.nativeElement as HTMLElement;
    const toggle = element.querySelector<HTMLButtonElement>('.group-toggle')!;
    expect(toggle.getAttribute('aria-expanded')).toBe('false');
    expect(element.querySelector<HTMLElement>('#report-group-web-web-dashboard')?.hidden).toBe(
      true,
    );
    const toggled: unknown[] = [];
    fixture.componentInstance.groupToggle.subscribe((event) => toggled.push(event));
    toggle.click();
    expect(toggled).toEqual([{ platform: 'web', app: 'web-dashboard' }]);
    expect(element.querySelector('section')?.getAttribute('data-app')).toBe('web-dashboard');
  });
});
