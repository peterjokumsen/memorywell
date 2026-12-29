import { ComponentFixture, TestBed } from '@angular/core/testing';
import { By } from '@angular/platform-browser';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { AppComponent } from './app.component';
import { ComparisonViewerComponent } from './comparison-viewer.component';
import { DashboardDataService } from './dashboard/dashboard-data.service';
import {
  summarizeEntries,
  type ScreenshotManifest,
  type ScreenshotManifestEntry,
} from './manifest';
import { ReportDataService } from './report-data.service';
import { defaultFilters } from './report-filters';
import { REPORT_THEME_ATTRIBUTE, REPORT_THEME_STORAGE_KEY } from './report-theme';

const changed: ScreenshotManifestEntry = {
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

const entries: ScreenshotManifestEntry[] = [
  changed,
  {
    platform: 'web',
    app: 'web-shell',
    device: 'desktop-chrome',
    state: 'ready',
    status: 'unchanged',
    images: { current: 'images/current/web-shell/desktop-chrome/ready.png' },
  },
  {
    platform: 'mobile',
    app: 'mobile-app',
    device: 'iphone-15',
    state: 'ready',
    status: 'new',
    images: { current: 'images/current/mobile-app/iphone-15/ready.png' },
  },
  {
    platform: 'web',
    app: 'web-timeline',
    device: 'pixel-7',
    state: 'removed',
    status: 'removed',
    images: { previous: 'images/previous/web-timeline/pixel-7/removed.png' },
  },
];

function makeManifest(overrides: Partial<ScreenshotManifest> = {}): ScreenshotManifest {
  return {
    schemaVersion: 1,
    generatedAt: '2026-12-21T12:00:00Z',
    baseline: { label: 'nightly baseline' },
    summary: summarizeEntries(entries),
    entries,
    ...overrides,
  };
}

async function render(
  load: () => Promise<ScreenshotManifest> = async () => makeManifest(),
): Promise<ComponentFixture<AppComponent>> {
  await TestBed.configureTestingModule({
    imports: [AppComponent],
    providers: [
      { provide: ReportDataService, useValue: { load: vi.fn(load) } },
      {
        provide: DashboardDataService,
        useValue: { load: vi.fn(async () => ({ status: 'missing' as const })) },
      },
    ],
  }).compileComponents();
  const fixture = TestBed.createComponent(AppComponent);
  fixture.detectChanges();
  await fixture.whenStable();
  fixture.detectChanges();
  return fixture;
}

function viewerComponent(fixture: ComponentFixture<AppComponent>): ComparisonViewerComponent {
  const debug = fixture.debugElement.query(By.directive(ComparisonViewerComponent));
  expect(debug).not.toBeNull();
  return debug.componentInstance as ComparisonViewerComponent;
}

function viewer(element: HTMLElement): HTMLElement {
  const dialog = element.querySelector<HTMLElement>('[data-testid="lightbox"]');
  expect(dialog).not.toBeNull();
  return dialog as HTMLElement;
}

function clickButton(root: HTMLElement, label: string): void {
  const button = Array.from(root.querySelectorAll<HTMLButtonElement>('button')).find(
    (candidate) =>
      candidate.textContent?.trim() === label || candidate.getAttribute('aria-label') === label,
  );
  expect(button, `button ${label}`).toBeDefined();
  button!.click();
}

afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  if (typeof window !== 'undefined') {
    window.history.replaceState(null, '', '/');
  }
  if (typeof document !== 'undefined') {
    document.documentElement.removeAttribute(REPORT_THEME_ATTRIBUTE);
    document.documentElement.style.colorScheme = '';
  }
  try {
    localStorage.removeItem(REPORT_THEME_STORAGE_KEY);
  } catch {
    // Storage may be unavailable in a test environment.
  }
});

function appCountsOf(root: HTMLElement): string[] {
  return Array.from(root.querySelectorAll<HTMLElement>('.app-count-chip')).map((chip) =>
    (chip.textContent ?? '').replace(/\s+/g, ' ').trim(),
  );
}

function visit(url: string): void {
  window.history.replaceState(null, '', url);
}

function installReportThemeLocalStorage(): void {
  const values = new Map<string, string>();
  vi.stubGlobal('localStorage', {
    getItem: (key: string) => values.get(key) ?? null,
    setItem: (key: string, value: string) => values.set(key, value),
    removeItem: (key: string) => values.delete(key),
    clear: () => values.clear(),
    key: () => null,
    get length() {
      return values.size;
    },
  });
}

describe('AppComponent viewer', () => {
  beforeEach(() => {
    installReportThemeLocalStorage();
  });

  it('renders summary, groups, status badges, and changed side-by-side previews', async () => {
    const fixture = await render();
    const element = fixture.nativeElement as HTMLElement;

    expect(element.querySelector('h1')?.textContent).toContain('Screenshot report');
    expect(element.textContent).toContain('nightly baseline');
    expect(element.querySelectorAll('.entry-card')).toHaveLength(4);
    const changedCard = element.querySelector('[data-status="changed"]');
    expect(changedCard?.querySelectorAll('.compare-figure')).toHaveLength(3);
    expect(changedCard?.textContent).toContain('25 of 100 pixels changed (25.00%)');
    expect(changedCard?.textContent).toContain('Inspect comparison');
  });

  it('offers all available comparison modes and a draggable overlay slider', async () => {
    const fixture = await render();
    const element = fixture.nativeElement as HTMLElement;
    clickButton(
      element.querySelector('[data-status="changed"]') as HTMLElement,
      'Inspect comparison',
    );
    fixture.detectChanges();

    const dialog = viewer(element);
    for (const label of [
      'Side by side',
      'Overlay slider',
      'Pixel diff',
      'Blink',
      'Current only',
      'Baseline only',
    ]) {
      expect(
        Array.from(dialog.querySelectorAll('button')).some(
          (button) => button.textContent?.trim() === label,
        ),
        label,
      ).toBe(true);
    }

    clickButton(dialog, 'Overlay slider');
    fixture.detectChanges();
    const range = dialog.querySelector<HTMLInputElement>('input[type="range"]');
    expect(range).not.toBeNull();
    range!.value = '25';
    range!.dispatchEvent(new Event('input'));
    fixture.detectChanges();
    expect(viewerComponent(fixture).overlayPosition()).toBe(25);

    clickButton(dialog, 'Pixel diff');
    fixture.detectChanges();
    expect(dialog.querySelector('.viewer-image')?.getAttribute('src')).toContain('diff/');
  });

  it('disables unavailable modes with an explanation for new/removed/unchanged entries', async () => {
    const fixture = await render();
    const element = fixture.nativeElement as HTMLElement;
    const newCard = element.querySelector('[data-status="new"]') as HTMLElement;
    clickButton(newCard, newCard.querySelector('button')?.getAttribute('aria-label') ?? '');
    fixture.detectChanges();
    let dialog = viewer(element);
    expect(dialog.textContent).toContain('New screenshot — no baseline is available yet.');
    const baselineMode = Array.from(dialog.querySelectorAll<HTMLButtonElement>('button')).find(
      (button) => button.textContent?.trim() === 'Baseline only',
    );
    expect(baselineMode?.disabled).toBe(true);
    expect(dialog.textContent).toContain('Baseline image is unavailable for this entry.');
    clickButton(dialog, 'Close');
    fixture.detectChanges();

    const removedCard = element.querySelector('[data-status="removed"]') as HTMLElement;
    clickButton(removedCard, removedCard.querySelector('button')?.getAttribute('aria-label') ?? '');
    fixture.detectChanges();
    dialog = viewer(element);
    expect(dialog.textContent).toContain('only the baseline image is available');
    expect(dialog.querySelector('.viewer-image')?.getAttribute('src')).toContain('previous/');
  });

  it('navigates previous/next within filtered entries and supports keyboard and focus restore', async () => {
    const fixture = await render();
    const element = fixture.nativeElement as HTMLElement;
    const trigger = element.querySelector<HTMLButtonElement>('[data-status="changed"] button');
    trigger!.focus();
    trigger!.click();
    fixture.detectChanges();
    let dialog = viewer(element);

    dialog.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true }));
    fixture.detectChanges();
    expect(viewer(element).textContent).toContain('web-shell');

    dialog = viewer(element);
    dialog.dispatchEvent(new KeyboardEvent('keydown', { key: 'ArrowLeft', bubbles: true }));
    fixture.detectChanges();
    expect(viewer(element).textContent).toContain('web-dashboard');

    dialog = viewer(element);
    dialog.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    fixture.detectChanges();
    expect(element.querySelector('[data-testid="lightbox"]')).toBeNull();
    await Promise.resolve();
    expect(document.activeElement).toBe(trigger);
  });

  it('applies filter scope to viewer previous/next navigation', async () => {
    const fixture = await render();
    const element = fixture.nativeElement as HTMLElement;
    fixture.componentInstance.updateFilter('status', 'attention');
    fixture.detectChanges();
    const changedCard = element.querySelector('[data-status="changed"]') as HTMLElement;
    clickButton(changedCard, 'Inspect comparison');
    fixture.detectChanges();
    const dialog = viewer(element);
    clickButton(dialog, 'Next');
    fixture.detectChanges();
    expect(viewer(element).textContent).toContain('mobile-app');
    expect(viewer(element).textContent).not.toContain('web-shell');
  });

  it('supports zoom, pan on pointer drag, actual size and fit reset', async () => {
    const fixture = await render();
    const element = fixture.nativeElement as HTMLElement;
    clickButton(
      element.querySelector('[data-status="changed"]') as HTMLElement,
      'Inspect comparison',
    );
    fixture.detectChanges();
    const dialog = viewer(element);
    clickButton(dialog, 'Zoom in');
    fixture.detectChanges();
    expect(viewerComponent(fixture).zoom()).toBe(1.25);
    const stage = dialog.querySelector<HTMLElement>('.viewer-stage') as HTMLElement;
    stage.dispatchEvent(
      new PointerEvent('pointerdown', {
        pointerId: 1,
        button: 0,
        clientX: 10,
        clientY: 10,
        bubbles: true,
      }),
    );
    stage.dispatchEvent(
      new PointerEvent('pointermove', { pointerId: 1, clientX: 30, clientY: 25, bubbles: true }),
    );
    stage.dispatchEvent(
      new PointerEvent('pointerup', { pointerId: 1, clientX: 30, clientY: 25, bubbles: true }),
    );
    fixture.detectChanges();
    expect(viewerComponent(fixture).pan()).toEqual({ x: 20, y: 15 });

    clickButton(dialog, 'Actual size');
    fixture.detectChanges();
    expect(viewerComponent(fixture).actualSize()).toBe(true);
    expect(dialog.querySelector('.viewer-image--actual')).not.toBeNull();
    clickButton(dialog, 'Fit to screen');
    fixture.detectChanges();
    expect(viewerComponent(fixture).actualSize()).toBe(false);
    expect(viewerComponent(fixture).zoom()).toBe(1);
  });

  it('shows dimension mismatch and broken image fallbacks without stretching', async () => {
    const fixture = await render();
    const element = fixture.nativeElement as HTMLElement;
    clickButton(
      element.querySelector('[data-status="changed"]') as HTMLElement,
      'Inspect comparison',
    );
    fixture.detectChanges();
    const component = viewerComponent(fixture);
    viewerComponent(fixture).onImageLoad(changed, 'previous', {
      target: { naturalWidth: 800, naturalHeight: 1200 },
    } as unknown as Event);
    viewerComponent(fixture).onImageLoad(changed, 'current', {
      target: { naturalWidth: 800, naturalHeight: 1400 },
    } as unknown as Event);
    fixture.detectChanges();
    expect(viewer(element).textContent).toContain('Image dimensions differ');
    expect(viewer(element).textContent).toContain('800×1200px');
    viewerComponent(fixture).onImageError(changed, 'previous');
    fixture.detectChanges();
    expect(viewer(element).textContent).toContain('Previous image unavailable');
  });

  it('toggles user-controlled blink and respects reduced motion', async () => {
    const fixture = await render();
    const element = fixture.nativeElement as HTMLElement;
    clickButton(
      element.querySelector('[data-status="changed"]') as HTMLElement,
      'Inspect comparison',
    );
    fixture.detectChanges();
    const dialog = viewer(element);
    clickButton(dialog, 'Start blink');
    fixture.detectChanges();
    expect(viewerComponent(fixture).blinkOn()).toBe(true);
    expect(dialog.textContent).toContain('Showing baseline frame');
    clickButton(viewer(element), 'Stop blink');
    fixture.detectChanges();
    expect(viewerComponent(fixture).blinkOn()).toBe(false);

    fixture.componentInstance.reducedMotion.set(true);
    fixture.componentInstance.setViewerMode('overlay');
    fixture.detectChanges();
    const blinkButton = Array.from(
      viewer(element).querySelectorAll<HTMLButtonElement>('button'),
    ).find((button) => button.textContent?.trim().startsWith('Start blink'));
    expect(blinkButton?.disabled).toBe(true);
    expect(viewer(element).textContent).toContain(
      'Blink is disabled because reduced motion is preferred.',
    );
  });

  it('provides download links and full-screen support when available', async () => {
    const requestFullscreen = vi.fn().mockResolvedValue(undefined);
    vi.stubGlobal('HTMLElement', globalThis.HTMLElement);
    Object.defineProperty(HTMLElement.prototype, 'requestFullscreen', {
      configurable: true,
      value: requestFullscreen,
    });
    const fixture = await render();
    const element = fixture.nativeElement as HTMLElement;
    clickButton(
      element.querySelector('[data-status="changed"]') as HTMLElement,
      'Inspect comparison',
    );
    fixture.detectChanges();
    const dialog = viewer(element);
    expect(
      dialog.querySelector('a[download="web-dashboard-desktop-chrome-populated-current.png"]'),
    ).not.toBeNull();
    clickButton(dialog, 'Full screen');
    expect(requestFullscreen).toHaveBeenCalled();
  });

  it('filters by multi-select platform and status including changed/new/removed only', async () => {
    const fixture = await render();
    const element = fixture.nativeElement as HTMLElement;
    const platformCheckbox = element.querySelector<HTMLInputElement>(
      '[data-testid="filter-platform"] input[value="mobile"]',
    );
    platformCheckbox!.checked = true;
    platformCheckbox!.dispatchEvent(new Event('change'));
    fixture.detectChanges();
    expect(fixture.componentInstance.filters().platforms).toEqual(['mobile']);
    expect(element.querySelectorAll('.entry-card')).toHaveLength(1);

    fixture.componentInstance.resetFilters();
    fixture.detectChanges();
    for (const status of ['changed', 'new', 'removed']) {
      const checkbox = element.querySelector<HTMLInputElement>(
        `[data-testid="filter-status"] input[value="${status}"]`,
      );
      checkbox!.checked = true;
      checkbox!.dispatchEvent(new Event('change'));
    }
    fixture.detectChanges();
    expect(fixture.componentInstance.filters().statuses).toEqual(['changed', 'new', 'removed']);
    expect(element.querySelectorAll('.entry-card')).toHaveLength(3);
    expect(element.textContent).toContain('Showing 3 of 4 screenshots');
  });

  it('sorts change magnitude while preserving filters, result counts and direct viewer access', async () => {
    const small = {
      ...changed,
      state: 'small-change',
      app: 'web-timeline',
      diffPixels: 1,
      comparisonPixels: 100,
    };
    const all = [...entries, small];
    const fixture = await render(async () =>
      makeManifest({ entries: all, summary: summarizeEntries(all) }),
    );
    const element = fixture.nativeElement as HTMLElement;
    fixture.componentInstance.updateFilter('status', 'attention');
    fixture.detectChanges();
    expect(element.textContent).toContain('Showing 4 of 5 screenshots');

    const sortSelect = element.querySelector<HTMLSelectElement>('[data-testid="sort-order"]');
    expect(sortSelect).not.toBeNull();
    sortSelect!.value = 'smallest-change';
    sortSelect!.dispatchEvent(new Event('change'));
    fixture.detectChanges();

    expect(fixture.componentInstance.sortKey()).toBe('smallest-change');
    expect(element.textContent).toContain('Showing 4 of 5 screenshots');
    const cardsAfter = Array.from(element.querySelectorAll<HTMLElement>('.entry-card h3')).map(
      (heading) => heading.textContent?.trim(),
    );
    expect(cardsAfter[0]).toBe('small-change');
    expect(element.querySelector('[data-status="changed"] .inspect-button')?.textContent).toContain(
      'Inspect comparison',
    );
    expect(element.textContent).toContain('1 of 100 pixels changed (1.00%)');
    expect(element.textContent).not.toContain('0.00%');
  });

  it('makes summary cards actionable status filters with accurate filtered counts', async () => {
    const fixture = await render();
    const element = fixture.nativeElement as HTMLElement;
    const changedCard = element.querySelector<HTMLButtonElement>('.summary-changed');
    const totalCard = element.querySelectorAll<HTMLButtonElement>('.summary-item')[4];
    expect(changedCard).not.toBeNull();
    expect(changedCard!.getAttribute('aria-pressed')).toBe('false');

    changedCard!.click();
    fixture.detectChanges();
    expect(fixture.componentInstance.filters().statuses).toEqual(['changed']);
    expect(changedCard!.getAttribute('aria-pressed')).toBe('true');
    expect(element.querySelectorAll('.entry-card')).toHaveLength(1);
    expect(element.textContent).toContain('Showing 1 of 4 screenshots');

    changedCard!.click();
    fixture.detectChanges();
    expect(fixture.componentInstance.filters().statuses).toEqual([]);
    expect(element.querySelectorAll('.entry-card')).toHaveLength(4);

    const newCard = element.querySelector<HTMLButtonElement>('.summary-new')!;
    newCard.click();
    fixture.detectChanges();
    expect(fixture.componentInstance.filters().statuses).toEqual(['new']);
    expect(element.querySelectorAll('.entry-card')).toHaveLength(1);
    totalCard.click();
    fixture.detectChanges();
    expect(fixture.componentInstance.filters().statuses).toEqual([]);
    expect(totalCard.getAttribute('aria-pressed')).toBe('true');
  });

  it('displays capture/comparison status, provenance and notices truthfully', async () => {
    const fixture = await render(async () =>
      makeManifest({
        baseline: {
          label: 'nightly run #100',
          run: {
            runId: 100,
            runUrl: 'https://github.com/org/repo/actions/runs/100',
            commit: 'base123',
            branch: 'main',
          },
        },
        current: {
          runId: 101,
          runUrl: 'https://github.com/org/repo/actions/runs/101',
          commit: 'head456',
          branch: 'feat/x',
          pullRequest: 42,
          capturedAt: '2026-12-21T03:00:00Z',
          status: 'succeeded',
          scope: 'affected',
        },
        capture: { status: 'partial', scope: 'affected', complete: false },
        comparison: { status: 'compared', complete: true },
      }),
    );
    const element = fixture.nativeElement as HTMLElement;
    expect(element.textContent).toContain('Partial');
    expect(element.textContent).toContain('Affected apps only (PR scope)');
    expect(element.textContent).toContain('Incomplete');
    expect(element.textContent).toContain('Compared');
    expect(element.textContent).toContain('head456');
    expect(element.textContent).toContain('base123');
    expect(element.textContent).toContain('42');
    expect(
      element.querySelector('a[href="https://github.com/org/repo/actions/runs/101"]'),
    ).not.toBeNull();
    expect(element.textContent).toContain('Incomplete capture');
    expect(element.textContent).toContain('does not claim full app coverage');
  });

  it('shows a prominent awaiting-baseline state for first runs and zero entries', async () => {
    const awaiting = await render(async () =>
      makeManifest({
        baseline: undefined,
        entries: [],
        summary: summarizeEntries([]),
        capture: { status: 'succeeded', scope: 'full', complete: true },
        comparison: { status: 'awaiting-baseline', complete: false },
      }),
    );
    const awaitingElement = awaiting.nativeElement as HTMLElement;
    expect(awaitingElement.textContent).toContain('Awaiting baseline');
    expect(awaitingElement.textContent).toContain('not regressions');
    expect(awaitingElement.textContent).toContain('No screenshots in this report');
  });

  it('shows an unavailable baseline notice for missing or expired artifacts', async () => {
    const unavailable = await render(async () =>
      makeManifest({
        baseline: { label: 'unavailable (baseline artifact missing or expired)' },
        current: {
          runId: 101,
          runUrl: 'https://github.com/org/repo/actions/runs/101',
          commit: 'head456',
          branch: 'feat/x',
          pullRequest: 42,
          status: 'succeeded',
          scope: 'affected',
        },
        capture: {
          status: 'succeeded',
          scope: 'affected',
          complete: true,
          apps: ['web-dashboard'],
        },
        comparison: { status: 'unavailable', complete: false },
      }),
    );
    const element = unavailable.nativeElement as HTMLElement;
    expect(element.textContent).toContain('Comparison unavailable');
    expect(element.textContent).toContain('missing or expired');
    expect(element.textContent).toContain('Affected apps only');
    expect(element.textContent).toContain('head456');
  });

  it('shows failed capture prominently for failed zero-entry capture runs', async () => {
    const failed = await render(async () =>
      makeManifest({
        entries: [],
        summary: summarizeEntries([]),
        capture: { status: 'failed', scope: 'full', complete: false },
        comparison: { status: 'failed', complete: false },
      }),
    );
    const failedElement = failed.nativeElement as HTMLElement;
    expect(failedElement.textContent).toContain('Capture failed');
    expect(failedElement.textContent).toContain('zero screenshots');
    expect(failedElement.querySelector('[role="alert"]')).not.toBeNull();
  });

  it('renders legacy manifests without provenance as unknown rather than failed', async () => {
    const legacy = makeManifest();
    const fixture = await render(async () => legacy);
    const element = fixture.nativeElement as HTMLElement;
    expect(element.textContent).toContain('Capture status');
    expect(element.textContent).toContain('Unknown');
    expect(element.textContent).not.toContain('Open run');
  });

  it('shows an error when the manifest cannot be loaded', async () => {
    const fixture = await render(async () => {
      throw new Error('manifest missing');
    });
    const element = fixture.nativeElement as HTMLElement;
    expect(element.querySelector('[role="alert"]')?.textContent).toContain('manifest missing');
  });

  it('traps keyboard focus inside the viewer and ignores invalid pan/slider inputs', async () => {
    const fixture = await render();
    const element = fixture.nativeElement as HTMLElement;
    clickButton(
      element.querySelector('[data-status="changed"]') as HTMLElement,
      'Inspect comparison',
    );
    fixture.detectChanges();
    const dialog = viewer(element);
    const focusable = Array.from(
      dialog.querySelectorAll<HTMLElement>(
        'button:not([disabled]), a[href], input:not([disabled])',
      ),
    );
    const first = focusable[0];
    const last = focusable.at(-1) as HTMLElement;
    last.focus();
    const tab = new KeyboardEvent('keydown', { key: 'Tab', bubbles: true, cancelable: true });
    last.dispatchEvent(tab);
    expect(tab.defaultPrevented).toBe(true);
    expect(document.activeElement).toBe(first);
    first.focus();
    const shiftTab = new KeyboardEvent('keydown', {
      key: 'Tab',
      shiftKey: true,
      bubbles: true,
      cancelable: true,
    });
    first.dispatchEvent(shiftTab);
    expect(shiftTab.defaultPrevented).toBe(true);
    expect(document.activeElement).toBe(last);

    const stage = dialog.querySelector<HTMLElement>('.viewer-stage') as HTMLElement;
    stage.dispatchEvent(
      new PointerEvent('pointerdown', {
        pointerId: 1,
        button: 0,
        clientX: 1,
        clientY: 1,
        bubbles: true,
      }),
    );
    stage.dispatchEvent(
      new PointerEvent('pointermove', { pointerId: 1, clientX: 10, clientY: 10, bubbles: true }),
    );
    stage.dispatchEvent(
      new PointerEvent('pointerup', { pointerId: 1, clientX: 10, clientY: 10, bubbles: true }),
    );
    expect(viewerComponent(fixture).pan()).toEqual({ x: 0, y: 0 });
    viewerComponent(fixture).setOverlayPosition('not-a-number');
    expect(viewerComponent(fixture).overlayPosition()).toBe(50);
  });

  it('handles missing-mode fallbacks, unchanged entries and focus restoration', async () => {
    const fixture = await render();
    const element = fixture.nativeElement as HTMLElement;
    const unchangedCard = element.querySelector('[data-status="unchanged"]') as HTMLElement;
    clickButton(
      unchangedCard,
      unchangedCard.querySelector('button')?.getAttribute('aria-label') ?? '',
    );
    fixture.detectChanges();
    const dialog = viewer(element);
    expect(dialog.textContent).toContain('No visual change detected against the baseline.');
    fixture.componentInstance.setViewerMode('overlay');
    viewerComponent(fixture).onViewerKeydown(new KeyboardEvent('keydown', { key: 'ArrowLeft' }));
    fixture.detectChanges();
    expect(viewer(element).querySelector('.viewer-image')?.getAttribute('src')).toContain(
      'previous/',
    );
    viewerComponent(fixture).onImageLoad(changed, 'current', {
      target: { naturalWidth: 0, naturalHeight: 0 },
    } as unknown as Event);
    viewerComponent(fixture).onImageError(changed, 'current');
    viewerComponent(fixture).onImageLoad(changed, 'current', {
      target: { naturalWidth: 100, naturalHeight: 100 },
    } as unknown as Event);
    expect(viewerComponent(fixture).isImageFailed(changed, 'current')).toBe(false);
    fixture.componentInstance.reducedMotion.set(true);
    fixture.detectChanges();
    viewerComponent(fixture).toggleBlink();
    expect(viewerComponent(fixture).blinkOn()).toBe(false);
    clickButton(viewer(element), 'Close');
    fixture.detectChanges();
    expect(element.querySelector('[data-testid="lightbox"]')).toBeNull();
  });

  it('handles fullscreen errors and single-entry navigation guards', async () => {
    const requestFullscreen = vi.fn().mockRejectedValue(new Error('denied'));
    Object.defineProperty(HTMLElement.prototype, 'requestFullscreen', {
      configurable: true,
      value: requestFullscreen,
    });
    const fixture = await render();
    const element = fixture.nativeElement as HTMLElement;
    fixture.componentInstance.updateFilter('status', 'changed');
    fixture.detectChanges();
    clickButton(
      element.querySelector('[data-status="changed"]') as HTMLElement,
      'Inspect comparison',
    );
    fixture.detectChanges();
    clickButton(viewer(element), 'Next');
    expect(viewer(element).textContent).toContain('web-dashboard');
    clickButton(viewer(element), 'Full screen');
    await Promise.resolve();
    expect(requestFullscreen).toHaveBeenCalled();
    clickButton(viewer(element), 'Close');
    fixture.detectChanges();
    const afterClose = fixture.componentInstance.viewerEntry;
    expect(afterClose()).toBeNull();
  });

  it('restores filters, theme, sort, view, stable screenshot identity and viewer mode from nested Pages URLs', async () => {
    const dark: ScreenshotManifestEntry = {
      ...changed,
      state: 'populated-dark',
      status: 'unchanged',
      images: {
        current: 'images/current/web-dashboard/desktop-chrome/populated-dark.png',
      },
      diffPixels: undefined,
      comparisonPixels: undefined,
    };
    const all = [changed, dark];
    visit(
      '/pr/42/?app=web-dashboard&theme=light&status=changed&sort=largest-change&view=changes&shot=web%2Fweb-dashboard%2Fdesktop-chrome%2Fpopulated&mode=overlay',
    );
    const fixture = await render(async () =>
      makeManifest({ entries: all, summary: summarizeEntries(all) }),
    );
    const element = fixture.nativeElement as HTMLElement;
    expect(window.location.pathname).toBe('/pr/42/');
    expect(window.location.search).toContain('shot=web%2Fweb-dashboard');
    expect(fixture.componentInstance.filters()).toMatchObject({
      apps: ['web-dashboard'],
      themes: ['light'],
      statuses: ['changed'],
    });
    expect(fixture.componentInstance.sortKey()).toBe('largest-change');
    expect(fixture.componentInstance.reportView()).toBe('changes');
    expect(fixture.componentInstance.viewerEntry()?.state).toBe('populated');
    expect(fixture.componentInstance.viewerMode()).toBe('overlay');
    expect(
      element.querySelector('[data-testid="view-changes"]')?.getAttribute('aria-pressed'),
    ).toBe('true');
    const dialog = viewer(element);
    expect(dialog.querySelector('.viewer-image')?.getAttribute('src')).toBe(
      'images/previous/web-dashboard/desktop-chrome/populated.png',
    );
    expect(dialog.querySelector('.viewer-image')?.getAttribute('src')?.startsWith('/')).toBe(false);
  });

  it('restores context from pushed history entries across popstate back and forward traversal', async () => {
    const fixture = await render();
    const element = fixture.nativeElement as HTMLElement;
    const pushSpy = vi.spyOn(window.history, 'pushState');
    fixture.componentInstance.updateFilter('status', 'attention');
    fixture.detectChanges();
    expect(pushSpy).toHaveBeenCalled();
    const filteredUrl = `${window.location.pathname}${window.location.search}`;
    expect(window.location.search).toContain('status=changed');

    clickButton(
      element.querySelector('[data-status="changed"]') as HTMLElement,
      'Inspect comparison',
    );
    fixture.detectChanges();
    const screenshotUrl = `${window.location.pathname}${window.location.search}`;
    expect(window.location.search).toContain('shot=web%2Fweb-dashboard');
    expect(pushSpy.mock.calls.some((call) => String(call[2]).includes('shot='))).toBe(true);

    window.history.replaceState(null, '', filteredUrl);
    window.dispatchEvent(new PopStateEvent('popstate'));
    fixture.detectChanges();
    expect(element.querySelector('[data-testid="lightbox"]')).toBeNull();
    expect(fixture.componentInstance.filters().statuses).toEqual(['changed', 'new', 'removed']);
    expect(element.querySelectorAll('.entry-card')).toHaveLength(3);

    window.history.replaceState(null, '', screenshotUrl);
    window.dispatchEvent(new PopStateEvent('popstate'));
    fixture.detectChanges();
    expect(viewer(element).textContent).toContain('web-dashboard');
    expect(fixture.componentInstance.filters().statuses).toEqual(['changed', 'new', 'removed']);
  });

  it('copies filtered-view and selected-screenshot links with mutable latest-report context', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined);
    const originalClipboard = Object.getOwnPropertyDescriptor(navigator, 'clipboard');
    Object.defineProperty(navigator, 'clipboard', {
      configurable: true,
      value: { writeText },
    });
    try {
      visit('/nightly/');
      const fixture = await render(async () =>
        makeManifest({
          current: {
            runId: 101,
            runUrl: 'https://github.com/org/repo/actions/runs/101',
            commit: 'head456',
            branch: 'feat/x',
            pullRequest: 42,
            status: 'succeeded',
            scope: 'affected',
          },
        }),
      );
      const element = fixture.nativeElement as HTMLElement;
      expect(element.textContent).toContain('Latest report link — mutable');
      expect(element.textContent).toContain('not an immutable historical snapshot');
      expect(element.textContent).toContain('run 101 · commit head456');

      fixture.componentInstance.updateFilter('status', 'changed');
      fixture.componentInstance.updateSort('largest-change');
      fixture.componentInstance.updateView('changes');
      fixture.detectChanges();
      await fixture.componentInstance.copyFilteredViewLink();
      fixture.detectChanges();
      expect(writeText).toHaveBeenCalledTimes(1);
      const viewUrl = new URL(String(writeText.mock.calls[0][0]));
      expect(viewUrl.pathname).toBe('/nightly/');
      expect(viewUrl.searchParams.get('status')).toBe('changed');
      expect(viewUrl.searchParams.get('sort')).toBe('largest-change');
      expect(viewUrl.searchParams.get('view')).toBe('changes');
      expect(viewUrl.searchParams.get('shot')).toBeNull();
      expect(element.textContent).toContain('View link copied (latest report URL).');

      clickButton(
        element.querySelector('[data-status="changed"]') as HTMLElement,
        'Inspect comparison',
      );
      fixture.detectChanges();
      fixture.componentInstance.setViewerMode('overlay');
      fixture.detectChanges();
      await fixture.componentInstance.copyScreenshotLink();
      fixture.detectChanges();
      expect(writeText).toHaveBeenCalledTimes(2);
      const screenshotUrl = new URL(String(writeText.mock.calls[1][0]));
      expect(screenshotUrl.pathname).toBe('/nightly/');
      const shot = screenshotUrl.searchParams.get('shot');
      expect(shot).toBe('web/web-dashboard/desktop-chrome/populated');
      expect(screenshotUrl.searchParams.get('mode')).toBe('overlay');
      expect(screenshotUrl.searchParams.get('status')).toBe('changed');
      expect(viewer(element).textContent).toContain('Screenshot link copied (latest report URL).');
      expect(viewer(element).textContent).toContain('Latest report link — mutable');
    } finally {
      if (originalClipboard) {
        Object.defineProperty(navigator, 'clipboard', originalClipboard);
      } else {
        delete (navigator as unknown as { clipboard?: unknown }).clipboard;
      }
    }
  });

  it('provides a manual copy fallback when the clipboard API is unavailable', async () => {
    delete (navigator as unknown as { clipboard?: unknown }).clipboard;
    visit('/nightly/');
    const fixture = await render();
    const element = fixture.nativeElement as HTMLElement;
    await fixture.componentInstance.copyFilteredViewLink();
    fixture.detectChanges();
    expect(fixture.componentInstance.copyStatus()).toContain('Copy unavailable');
    expect(fixture.componentInstance.copyFallbackUrl()).toContain('/nightly/');
    expect(element.textContent).toContain('Copy manually:');
  });

  it('shows clear fallback notices for missing linked screenshots and invalid legacy parameters', async () => {
    visit(
      '/pr/7/?utm_source=email&status=weird&shot=web%2Fweb-dashboard%2Fdesktop-chrome%2Fmissing',
    );
    const fixture = await render();
    const element = fixture.nativeElement as HTMLElement;
    expect(element.querySelector('[data-testid="lightbox"]')).toBeNull();
    expect(element.querySelectorAll('.entry-card')).toHaveLength(4);
    expect(element.textContent).toContain('Unknown status filter "weird" was ignored.');
    expect(element.textContent).toContain('is not present in this report');
    expect(window.location.pathname).toBe('/pr/7/');
  });

  it('filters by theme, supports legacy filter-only URLs and keeps theme in copied links', async () => {
    const dark: ScreenshotManifestEntry = {
      ...changed,
      state: 'populated-dark',
      status: 'unchanged',
      images: { current: 'images/current/web-dashboard/desktop-chrome/populated-dark.png' },
      diffPixels: undefined,
      comparisonPixels: undefined,
    };
    const all = [...entries, dark];
    visit('/nightly/?platform=web&theme=dark');
    const fixture = await render(async () =>
      makeManifest({ entries: all, summary: summarizeEntries(all) }),
    );
    const element = fixture.nativeElement as HTMLElement;
    expect(fixture.componentInstance.filters().themes).toEqual(['dark']);
    expect(element.querySelectorAll('.entry-card')).toHaveLength(1);
    expect(element.querySelector('.entry-card h3')?.textContent).toBe('populated-dark');
    expect(element.querySelector('[data-testid="filter-theme"]')).not.toBeNull();
    expect(element.textContent).toContain('Showing 1 of 5 screenshots');

    const darkCheckbox = element.querySelector<HTMLInputElement>(
      '[data-testid="filter-theme"] input[value="dark"]',
    );
    darkCheckbox!.checked = false;
    darkCheckbox!.dispatchEvent(new Event('change'));
    const lightCheckbox = element.querySelector<HTMLInputElement>(
      '[data-testid="filter-theme"] input[value="light"]',
    );
    lightCheckbox!.checked = true;
    lightCheckbox!.dispatchEvent(new Event('change'));
    fixture.detectChanges();
    expect(fixture.componentInstance.filters().themes).toEqual(['light']);
    expect(window.location.search).toContain('theme=light');
    expect(element.textContent).not.toContain('Unknown theme filter');
  });

  it('defaults to Matrix when expected coverage exists, renders coverage statuses and opens exact cells', async () => {
    const expected = [
      {
        platform: 'web' as const,
        app: 'web-dashboard',
        device: 'desktop-chrome',
        state: 'populated',
        theme: 'light' as const,
      },
      {
        platform: 'web' as const,
        app: 'web-dashboard',
        device: 'pixel-7',
        state: 'populated',
        theme: 'light' as const,
      },
      {
        platform: 'web' as const,
        app: 'web-dashboard',
        device: 'desktop-chrome',
        state: 'populated-dark',
        theme: 'dark' as const,
      },
      {
        platform: 'web' as const,
        app: 'web-dashboard',
        device: 'pixel-7',
        state: 'populated-dark',
        theme: 'dark' as const,
      },
    ];
    const darkEntry: ScreenshotManifestEntry = {
      ...changed,
      state: 'populated-dark',
      status: 'unchanged',
      images: {
        current: 'images/current/web-dashboard/desktop-chrome/populated-dark.png',
      },
      diffPixels: undefined,
      comparisonPixels: undefined,
    };
    visit('/nightly/');
    const fixture = await render(async () =>
      makeManifest({
        entries: [changed, darkEntry],
        summary: summarizeEntries([changed, darkEntry]),
        expected,
        capture: { status: 'succeeded', scope: 'full', complete: true },
      }),
    );
    const element = fixture.nativeElement as HTMLElement;
    expect(fixture.componentInstance.reportView()).toBe('matrix');
    const matrixScroll = element.querySelector<HTMLElement>('.matrix-scroll');
    expect(matrixScroll?.tagName).toBe('SECTION');
    expect(matrixScroll?.getAttribute('aria-label')).toContain('web-dashboard');
    expect(element.querySelectorAll('button.matrix-cell').length).toBeGreaterThan(0);
    const headers = Array.from(element.querySelectorAll('.matrix-table thead th')).map((header) =>
      header.textContent?.trim(),
    );
    expect(headers).toEqual(['State', 'desktop-chrome', 'pixel-7']);
    expect(element.textContent).toContain('populated-dark');
    expect(element.textContent).toContain('dark');
    expect(element.textContent).toContain('Missing');

    const populatedRow = Array.from(element.querySelectorAll('.matrix-table tbody tr')).find(
      (row) =>
        row.querySelector('th')?.textContent?.includes('populated') &&
        !row.querySelector('th')?.textContent?.includes('dark'),
    );
    const openButton = populatedRow?.querySelector<HTMLButtonElement>('button.matrix-cell');
    expect(openButton?.textContent).toContain('Changed');
    expect(openButton?.getAttribute('aria-label')).toContain('Open populated on desktop-chrome');
    openButton!.click();
    fixture.detectChanges();
    expect(viewer(element).textContent).toContain('web-dashboard');
    expect(fixture.componentInstance.viewerEntry()).toBe(changed);

    fixture.componentInstance.updateView('gallery');
    fixture.detectChanges();
    expect(fixture.componentInstance.viewerEntry()).toBe(changed);
    expect(window.location.search).toContain('view=gallery');
    expect(element.querySelector('.gallery-grid')).not.toBeNull();
  });

  it('switches Gallery and Changes views while preserving filters and filtered counts', async () => {
    const fixture = await render();
    const element = fixture.nativeElement as HTMLElement;
    fixture.componentInstance.updateFilter('device', 'desktop-chrome');
    fixture.detectChanges();
    expect(element.textContent).toContain('Showing 2 of 4 screenshots');
    expect(element.querySelectorAll('.entry-card')).toHaveLength(2);

    element.querySelector<HTMLButtonElement>('[data-testid="view-gallery"]')!.click();
    fixture.detectChanges();
    expect(fixture.componentInstance.reportView()).toBe('gallery');
    expect(element.querySelectorAll('.entry-card')).toHaveLength(2);

    element.querySelector<HTMLButtonElement>('[data-testid="view-changes"]')!.click();
    fixture.detectChanges();
    expect(fixture.componentInstance.reportView()).toBe('changes');
    expect(fixture.componentInstance.filters().devices).toEqual(['desktop-chrome']);
    expect(element.textContent).toContain('Showing 2 of 4 screenshots');
    expect(element.querySelectorAll('.entry-card')).toHaveLength(1);
    expect(element.querySelector('.entry-card')?.getAttribute('data-status')).toBe('changed');
    const deviceCheckbox = element.querySelector<HTMLInputElement>(
      '[data-testid="filter-device"] input[value="desktop-chrome"]',
    );
    expect(deviceCheckbox?.checked).toBe(true);

    fixture.componentInstance.updateFilter('device', 'iphone-15');
    fixture.componentInstance.updateFilter('device', 'desktop-chrome');
    fixture.detectChanges();
    element.querySelector<HTMLButtonElement>('[data-testid="view-gallery"]')!.click();
    fixture.detectChanges();
    expect(element.querySelectorAll('.entry-card')).toHaveLength(2);
  });

  it('honors the OS report theme, persists explicit selection and leaves screenshot content theme untouched', async () => {
    const listeners = new Set<(event: MediaQueryListEvent) => void>();
    const mediaQuery = {
      matches: true,
      addEventListener: vi.fn((_type: string, listener: (event: MediaQueryListEvent) => void) => {
        listeners.add(listener);
      }),
      removeEventListener: vi.fn(
        (_type: string, listener: (event: MediaQueryListEvent) => void) => {
          listeners.delete(listener);
        },
      ),
    };
    vi.stubGlobal(
      'matchMedia',
      vi.fn((query: string) =>
        query.includes('prefers-reduced-motion')
          ? { matches: false, addEventListener: vi.fn(), removeEventListener: vi.fn() }
          : mediaQuery,
      ),
    );
    localStorage.setItem(REPORT_THEME_STORAGE_KEY, 'system');
    const fixture = await render();
    const element = fixture.nativeElement as HTMLElement;
    const image = element.querySelector('.entry-card img');
    const imageSource = image?.getAttribute('src');
    expect(fixture.componentInstance.themePreference()).toBe('system');
    expect(fixture.componentInstance.resolvedReportTheme()).toBe('dark');
    expect(document.documentElement.getAttribute(REPORT_THEME_ATTRIBUTE)).toBe('dark');
    expect(fixture.componentInstance.filters().themes).toEqual([]);

    clickButton(element, 'Light');
    fixture.detectChanges();
    expect(fixture.componentInstance.themePreference()).toBe('light');
    expect(fixture.componentInstance.resolvedReportTheme()).toBe('light');
    expect(document.documentElement.getAttribute(REPORT_THEME_ATTRIBUTE)).toBe('light');
    expect(localStorage.getItem(REPORT_THEME_STORAGE_KEY)).toBe('light');
    expect(element.querySelector('.entry-card img')?.getAttribute('src')).toBe(imageSource);
    expect(fixture.componentInstance.filters().themes).toEqual([]);

    for (const listener of listeners) {
      listener({ matches: true } as MediaQueryListEvent);
    }
    fixture.detectChanges();
    expect(fixture.componentInstance.resolvedReportTheme()).toBe('light');

    clickButton(element, 'System');
    fixture.detectChanges();
    expect(fixture.componentInstance.resolvedReportTheme()).toBe('dark');
    for (const listener of listeners) {
      listener({ matches: false } as MediaQueryListEvent);
    }
    fixture.detectChanges();
    expect(fixture.componentInstance.resolvedReportTheme()).toBe('light');
    expect(document.documentElement.getAttribute(REPORT_THEME_ATTRIBUTE)).toBe('light');

    fixture.componentInstance.setThemePreference('unknown' as never);
    expect(fixture.componentInstance.themePreference()).toBe('system');
    expect(document.activeElement).not.toBeNull();
  });

  it('renders long labels, status icons, broken image placeholders and theme controls for synthetic fixtures', async () => {
    const longEntry: ScreenshotManifestEntry = {
      ...changed,
      app: 'web-dashboard-with-an-extremely-long-application-name-for-mobile-layout',
      state: 'populated-with-a-very-long-state-label-that-must-wrap-without-overflowing',
      status: 'changed',
    };
    const entriesFixture: ScreenshotManifestEntry[] = [
      longEntry,
      {
        ...entries[1],
        app: longEntry.app,
        state: 'ready-dark',
        status: 'unchanged',
      },
      entries[2],
      entries[3],
    ];
    const fixture = await render(async () =>
      makeManifest({ entries: entriesFixture, summary: summarizeEntries(entriesFixture) }),
    );
    const element = fixture.nativeElement as HTMLElement;
    expect(element.textContent).toContain(longEntry.app);
    expect(element.textContent).toContain(longEntry.state);
    expect(element.querySelector('.status-changed .status-icon')?.textContent?.trim()).toBe('Δ');
    expect(element.querySelector('.status-new .status-icon')?.textContent?.trim()).toBe('+');
    expect(element.querySelector('.status-removed .status-icon')?.textContent?.trim()).toBe('−');
    expect(element.querySelector('.status-unchanged .status-icon')?.textContent?.trim()).toBe('=');
    expect(element.querySelectorAll('[data-testid^="report-theme-"]')).toHaveLength(3);

    clickButton(
      element.querySelector('[data-status="changed"]') as HTMLElement,
      'Inspect comparison',
    );
    fixture.detectChanges();
    viewerComponent(fixture).onImageError(longEntry, 'previous');
    fixture.detectChanges();
    expect(viewer(element).textContent).toContain('Previous image unavailable');
    expect(viewer(element).querySelector('.image-fallback')).not.toBeNull();
  });

  it('renders the loading state with report theme controls before the manifest resolves', async () => {
    let resolveManifest!: (manifest: ScreenshotManifest) => void;
    const pending = new Promise<ScreenshotManifest>((resolve) => {
      resolveManifest = resolve;
    });
    const fixture = await render(() => pending);
    const element = fixture.nativeElement as HTMLElement;
    expect(element.textContent).toContain('Loading screenshot report');
    expect(element.querySelector('[data-testid="report-theme-system"]')).not.toBeNull();

    resolveManifest(makeManifest());
    await pending;
    await fixture.whenStable();
    fixture.detectChanges();
    expect(element.textContent).toContain('Showing 4 of 4 screenshots');
  });

  it('keeps legacy manifests without expected coverage in Gallery and renders no false missing cells', async () => {
    const second: ScreenshotManifestEntry = {
      ...changed,
      device: 'pixel-7',
      state: 'onboarding',
      status: 'new',
      images: { current: 'images/current/web-dashboard/pixel-7/onboarding.png' },
      diffPixels: undefined,
      comparisonPixels: undefined,
    };
    const all = [changed, second];
    const fixture = await render(async () =>
      makeManifest({ entries: all, summary: summarizeEntries(all) }),
    );
    const element = fixture.nativeElement as HTMLElement;
    expect(fixture.componentInstance.reportView()).toBe('gallery');
    expect(element.querySelectorAll('.entry-card')).toHaveLength(2);
    expect(element.textContent).not.toContain('Missing');
    fixture.componentInstance.updateView('matrix');
    fixture.detectChanges();
    expect(element.querySelectorAll('.matrix-table').length).toBeGreaterThan(0);
    expect(element.textContent).toContain('Not present');
    expect(element.textContent).not.toContain('Missing');
  });

  it('syncs search, multi-select filters, active chips and per-app counts with the URL', async () => {
    const fixture = await render();
    const element = fixture.nativeElement as HTMLElement;
    const appCounts = Array.from(element.querySelectorAll<HTMLElement>('.app-count-chip')).map(
      (chip) => chip.textContent?.replace(/\s+/g, ' ').trim(),
    );
    expect(appCounts).toEqual(['mobile-app 1', 'web-dashboard 1', 'web-shell 1', 'web-timeline 1']);

    const search = element.querySelector<HTMLInputElement>('[data-testid="filter-search"]')!;
    search.value = 'desktop';
    search.dispatchEvent(new Event('input'));
    fixture.detectChanges();
    expect(fixture.componentInstance.filters().search).toBe('desktop');
    expect(window.location.search).toContain('q=desktop');
    expect(element.querySelectorAll('.entry-card')).toHaveLength(2);
    expect(element.textContent).toContain('Showing 2 of 4 screenshots');
    expect(element.querySelector('[data-testid="active-filters"]')?.textContent).toContain(
      'Search: desktop',
    );
    element.querySelector<HTMLButtonElement>('[aria-label="Remove Search: desktop"]')!.click();
    fixture.detectChanges();
    expect(fixture.componentInstance.filters().search).toBe('');
    expect(element.querySelectorAll('.entry-card')).toHaveLength(4);

    for (const app of ['web-dashboard', 'web-shell']) {
      const checkbox = element.querySelector<HTMLInputElement>(
        `[data-testid="filter-app"] input[value="${app}"]`,
      )!;
      checkbox.checked = true;
      checkbox.dispatchEvent(new Event('change'));
    }
    fixture.detectChanges();
    expect(fixture.componentInstance.filters().apps).toEqual(['web-dashboard', 'web-shell']);
    expect(element.querySelectorAll('.entry-card')).toHaveLength(2);
    expect(element.textContent).toContain('Showing 2 of 4 screenshots');
    expect(new URLSearchParams(window.location.search).getAll('app')).toEqual([
      'web-dashboard',
      'web-shell',
    ]);
    expect(appCountsOf(element)).toEqual([
      'mobile-app 1',
      'web-dashboard 1',
      'web-shell 1',
      'web-timeline 1',
    ]);

    element.querySelector<HTMLButtonElement>('[aria-label="Remove App: web-shell"]')!.click();
    fixture.detectChanges();
    expect(fixture.componentInstance.filters().apps).toEqual(['web-dashboard']);
    expect(appCountsOf(element)).toEqual([
      'mobile-app 1',
      'web-dashboard 1',
      'web-shell 1',
      'web-timeline 1',
    ]);

    search.value = 'does-not-exist';
    search.dispatchEvent(new Event('input'));
    fixture.detectChanges();
    expect(element.querySelector('[data-testid="filter-empty"]')?.textContent).toContain(
      'No screenshots match the current search and filters',
    );
    element.querySelector<HTMLButtonElement>('[data-testid="filter-empty"] button')!.click();
    fixture.detectChanges();
    expect(fixture.componentInstance.filters()).toEqual(defaultFilters());
    expect(element.querySelectorAll('.entry-card')).toHaveLength(4);
  });

  it('collapses application groups accessibly and collapses unchanged only in Changes view', async () => {
    const fixture = await render();
    const element = fixture.nativeElement as HTMLElement;
    const firstGroup = element.querySelector<HTMLElement>('.report-group')!;
    const toggle = firstGroup.querySelector<HTMLButtonElement>('.group-toggle')!;
    const panelId = toggle.getAttribute('aria-controls');
    expect(panelId).toBeTruthy();
    expect(toggle.getAttribute('aria-expanded')).toBe('true');
    expect(element.querySelector<HTMLElement>(`#${panelId}`)?.hidden).toBe(false);
    toggle.click();
    fixture.detectChanges();
    expect(toggle.getAttribute('aria-expanded')).toBe('false');
    expect(element.querySelector<HTMLElement>(`#${panelId}`)?.hidden).toBe(true);
    toggle.click();
    fixture.detectChanges();
    expect(toggle.getAttribute('aria-expanded')).toBe('true');

    expect(element.querySelectorAll('.entry-card')).toHaveLength(4);
    element.querySelector<HTMLButtonElement>('[data-testid="view-changes"]')!.click();
    fixture.detectChanges();
    expect(element.querySelectorAll('.entry-card')).toHaveLength(3);
    expect(element.textContent).toContain('Showing 4 of 4 screenshots');
    const unchangedToggle = element.querySelector<HTMLButtonElement>(
      '[data-testid="unchanged-toggle"]',
    )!;
    expect(unchangedToggle.getAttribute('aria-expanded')).toBe('false');
    expect(unchangedToggle.textContent).toContain('Show 1 unchanged screenshot');
    unchangedToggle.click();
    fixture.detectChanges();
    expect(unchangedToggle.getAttribute('aria-expanded')).toBe('true');
    expect(element.querySelectorAll('.entry-card')).toHaveLength(4);

    element.querySelector<HTMLButtonElement>('[data-testid="view-gallery"]')!.click();
    fixture.detectChanges();
    expect(element.querySelectorAll('.entry-card')).toHaveLength(4);
    expect(element.querySelector('[data-status="unchanged"]')).not.toBeNull();

    fixture.componentInstance.updateView('matrix');
    fixture.detectChanges();
    expect(element.textContent).toContain('Unchanged');
    expect(element.querySelector('[data-testid="unchanged-toggle"]')).toBeNull();
  });

  it('uses capture theme metadata for screenshot content filtering without coupling it to report theme', async () => {
    const expected = [
      {
        platform: 'web' as const,
        app: 'web-dashboard',
        device: 'desktop-chrome',
        state: 'populated',
        theme: 'dark' as const,
      },
    ];
    const fixture = await render(async () =>
      makeManifest({
        entries: [changed],
        summary: summarizeEntries([changed]),
        expected,
        capture: { status: 'succeeded', scope: 'full', complete: true },
      }),
    );
    const element = fixture.nativeElement as HTMLElement;
    const darkCheckbox = element.querySelector<HTMLInputElement>(
      '[data-testid="filter-theme"] input[value="dark"]',
    );
    expect(darkCheckbox).not.toBeNull();
    darkCheckbox!.checked = true;
    darkCheckbox!.dispatchEvent(new Event('change'));
    fixture.detectChanges();
    expect(fixture.componentInstance.filters().themes).toEqual(['dark']);
    expect(element.querySelectorAll('.matrix-cell').length).toBeGreaterThan(0);
    clickButton(element, 'Light');
    fixture.detectChanges();
    expect(fixture.componentInstance.filters().themes).toEqual(['dark']);
    expect(window.location.search).toContain('theme=dark');
  });

  it('handles a large synthetic fixture with lazy thumbnails and multi-select filtering', async () => {
    const largeEntries: ScreenshotManifestEntry[] = Array.from({ length: 120 }, (_, index) => {
      const app = `web-app-${String(index % 8).padStart(2, '0')}`;
      const device = ['desktop-chrome', 'ipad-gen-7', 'pixel-7'][index % 3];
      const state = `state-${String(index).padStart(3, '0')}${index % 5 === 0 ? '-dark' : ''}`;
      const status = (['changed', 'new', 'removed', 'unchanged'] as const)[index % 4];
      const images =
        status === 'changed'
          ? {
              current: `images/current/${app}/${device}/${state}.png`,
              previous: `images/previous/${app}/${device}/${state}.png`,
              diff: `images/diff/${app}/${device}/${state}.png`,
            }
          : status === 'removed'
            ? { previous: `images/previous/${app}/${device}/${state}.png` }
            : { current: `images/current/${app}/${device}/${state}.png` };
      return {
        platform: index % 10 === 0 ? 'mobile' : 'web',
        app,
        device,
        state,
        status,
        images,
        ...(status === 'changed' ? { diffPixels: 1, comparisonPixels: 100 } : {}),
      };
    });
    const fixture = await render(async () =>
      makeManifest({ entries: largeEntries, summary: summarizeEntries(largeEntries) }),
    );
    const element = fixture.nativeElement as HTMLElement;
    expect(element.querySelectorAll('.entry-card')).toHaveLength(120);
    const thumbnails = Array.from(element.querySelectorAll<HTMLImageElement>('.entry-card img'));
    expect(thumbnails.length).toBeGreaterThan(0);
    expect(thumbnails.every((image) => image.getAttribute('loading') === 'lazy')).toBe(true);
    expect(element.textContent).toContain('Showing 120 of 120 screenshots');

    const platform = element.querySelector<HTMLInputElement>(
      '[data-testid="filter-platform"] input[value="mobile"]',
    )!;
    platform.checked = true;
    platform.dispatchEvent(new Event('change'));
    fixture.detectChanges();
    expect(element.querySelectorAll('.entry-card')).toHaveLength(12);
    expect(element.textContent).toContain('Showing 12 of 120 screenshots');

    const sort = element.querySelector<HTMLSelectElement>('[data-testid="sort-order"]')!;
    sort.value = 'status';
    sort.dispatchEvent(new Event('change'));
    fixture.detectChanges();
    expect(fixture.componentInstance.sortKey()).toBe('status');
    expect(window.location.search).toContain('sort=status');
  });
});
