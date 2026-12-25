import { ComponentFixture, TestBed } from '@angular/core/testing';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { ComparisonViewerComponent } from './comparison-viewer.component';
import type { ScreenshotManifestEntry } from './manifest';
import type { ViewerMode } from './report-url';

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

const newEntry: ScreenshotManifestEntry = {
  platform: 'mobile',
  app: 'mobile-app',
  device: 'iphone-15',
  state: 'ready',
  status: 'new',
  images: { current: 'images/current/mobile-app/iphone-15/ready.png' },
};

const removedEntry: ScreenshotManifestEntry = {
  platform: 'web',
  app: 'web-timeline',
  device: 'pixel-7',
  state: 'removed',
  status: 'removed',
  images: { previous: 'images/previous/web-timeline/pixel-7/removed.png' },
};

async function render(
  overrides: {
    entry?: ScreenshotManifestEntry;
    entries?: readonly ScreenshotManifestEntry[];
    viewerIndex?: number;
    mode?: ViewerMode;
    reducedMotion?: boolean;
    copyStatus?: string | null;
    copyFallbackUrl?: string | null;
  } = {},
): Promise<ComponentFixture<ComparisonViewerComponent>> {
  await TestBed.configureTestingModule({
    imports: [ComparisonViewerComponent],
  }).compileComponents();
  const fixture = TestBed.createComponent(ComparisonViewerComponent);
  fixture.componentRef.setInput('entry', overrides.entry ?? changed);
  fixture.componentRef.setInput('entries', overrides.entries ?? [changed, newEntry]);
  fixture.componentRef.setInput('viewerIndex', overrides.viewerIndex ?? 0);
  fixture.componentRef.setInput('mode', overrides.mode ?? 'side-by-side');
  fixture.componentRef.setInput('reducedMotion', overrides.reducedMotion ?? false);
  fixture.componentRef.setInput('copyStatus', overrides.copyStatus ?? null);
  fixture.componentRef.setInput('copyFallbackUrl', overrides.copyFallbackUrl ?? null);
  fixture.componentRef.setInput('runContextLabel', 'run 101 · commit head456');
  fixture.detectChanges();
  return fixture;
}

function clickButton(root: HTMLElement, label: string): HTMLButtonElement {
  const button = Array.from(root.querySelectorAll<HTMLButtonElement>('button')).find(
    (candidate) =>
      candidate.textContent?.trim() === label || candidate.getAttribute('aria-label') === label,
  );
  expect(button, `button ${label}`).toBeDefined();
  button!.click();
  return button!;
}

afterEach(() => {
  TestBed.resetTestingModule();
  vi.useRealTimers();
  vi.restoreAllMocks();
});

describe('ComparisonViewerComponent', () => {
  it('renders comparison modes and emits navigation, mode, copy and close actions', async () => {
    const fixture = await render();
    const element = fixture.nativeElement as HTMLElement;
    const component = fixture.componentInstance;
    const dialog = element.querySelector<HTMLElement>('[data-testid="lightbox"]')!;
    expect(dialog.getAttribute('aria-modal')).toBe('true');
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
      ).toBe(true);
    }
    expect(dialog.textContent).toContain('1 / 2');

    const modes: ViewerMode[] = [];
    const steps: number[] = [];
    let copies = 0;
    let closes = 0;
    component.modeChange.subscribe((mode) => modes.push(mode));
    component.step.subscribe((delta) => steps.push(delta));
    component.copyScreenshotLink.subscribe(() => (copies += 1));
    component.viewerClose.subscribe(() => (closes += 1));

    clickButton(dialog, 'Overlay slider');
    expect(modes).toEqual(['overlay']);
    clickButton(dialog, 'Next');
    clickButton(dialog, 'Previous');
    expect(steps).toEqual([1, -1]);
    clickButton(dialog, 'Copy link');
    expect(copies).toBe(1);
    clickButton(dialog, 'Close');
    expect(closes).toBe(1);
    component.onEscape();
    expect(closes).toBe(2);
  });

  it('handles keyboard navigation, focus trapping and disables form-control arrow hijacking', async () => {
    const fixture = await render();
    const element = fixture.nativeElement as HTMLElement;
    const component = fixture.componentInstance;
    const dialog = element.querySelector<HTMLElement>('[data-testid="lightbox"]')!;
    const steps: number[] = [];
    component.step.subscribe((delta) => steps.push(delta));

    const right = new KeyboardEvent('keydown', {
      key: 'ArrowRight',
      bubbles: true,
      cancelable: true,
    });
    dialog.dispatchEvent(right);
    const left = new KeyboardEvent('keydown', {
      key: 'ArrowLeft',
      bubbles: true,
      cancelable: true,
    });
    dialog.dispatchEvent(left);
    expect(steps).toEqual([1, -1]);
    expect(right.defaultPrevented).toBe(true);

    clickButton(dialog, 'Overlay slider');
    fixture.componentRef.setInput('mode', 'overlay');
    fixture.detectChanges();
    const range = dialog.querySelector<HTMLInputElement>('input[type="range"]')!;
    const rangeArrow = new KeyboardEvent('keydown', {
      key: 'ArrowRight',
      bubbles: true,
      cancelable: true,
    });
    range.dispatchEvent(rangeArrow);
    expect(rangeArrow.defaultPrevented).toBe(false);
    expect(steps).toEqual([1, -1]);

    const focusables = Array.from(
      dialog.querySelectorAll<HTMLElement>(
        'button:not([disabled]), a[href], input:not([disabled]), [tabindex]:not([tabindex="-1"])',
      ),
    );
    const first = focusables[0];
    const last = focusables.at(-1)!;
    last.focus();
    const tab = new KeyboardEvent('keydown', { key: 'Tab', bubbles: true, cancelable: true });
    dialog.dispatchEvent(tab);
    expect(tab.defaultPrevented).toBe(true);
    expect(document.activeElement).toBe(first);
    first.focus();
    const shiftTab = new KeyboardEvent('keydown', {
      key: 'Tab',
      shiftKey: true,
      bubbles: true,
      cancelable: true,
    });
    dialog.dispatchEvent(shiftTab);
    expect(shiftTab.defaultPrevented).toBe(true);
    expect(document.activeElement).toBe(last);
  });

  it('disables unavailable modes with explanations for new and removed entries', async () => {
    const fixture = await render({
      entry: newEntry,
      entries: [newEntry],
      viewerIndex: 0,
      mode: 'current',
    });
    const element = fixture.nativeElement as HTMLElement;
    const dialog = element.querySelector<HTMLElement>('[data-testid="lightbox"]')!;
    expect(dialog.textContent).toContain('New screenshot — no baseline is available yet.');
    const baselineMode = Array.from(dialog.querySelectorAll<HTMLButtonElement>('button')).find(
      (button) => button.textContent?.trim() === 'Baseline only',
    );
    expect(baselineMode?.disabled).toBe(true);
    expect(dialog.textContent).toContain('Baseline image is unavailable for this entry.');
    expect(dialog.querySelector<HTMLButtonElement>('.viewer-toolbar button')?.disabled).toBe(true);
    expect(dialog.textContent).toContain('1 / 1');

    fixture.componentRef.setInput('entry', removedEntry);
    fixture.componentRef.setInput('entries', [removedEntry]);
    fixture.componentRef.setInput('mode', 'baseline');
    fixture.detectChanges();
    expect(dialog.textContent).toContain('only the baseline image is available');
    expect(dialog.querySelector('.viewer-image')?.getAttribute('src')).toContain('previous/');
  });

  it('supports zoom, pointer pan, actual size, fit reset and overlay positioning', async () => {
    const fixture = await render({ mode: 'overlay' });
    const element = fixture.nativeElement as HTMLElement;
    const component = fixture.componentInstance;
    const dialog = element.querySelector<HTMLElement>('[data-testid="lightbox"]')!;
    const range = dialog.querySelector<HTMLInputElement>('input[type="range"]')!;
    range.value = '25';
    range.dispatchEvent(new Event('input'));
    fixture.detectChanges();
    expect(component.overlayPosition()).toBe(25);
    expect(dialog.querySelector<HTMLElement>('.overlay-layer--current')?.style.clipPath).toBe(
      'inset(0 0 0 25%)',
    );
    component.setOverlayPosition('not-a-number');
    expect(component.overlayPosition()).toBe(25);
    component.setOverlayPosition(200);
    expect(component.overlayPosition()).toBe(100);

    clickButton(dialog, 'Zoom in');
    fixture.detectChanges();
    expect(component.zoom()).toBe(1.25);
    expect(dialog.querySelector<HTMLElement>('.viewer-image')?.style.transform).toContain(
      'scale(1.25)',
    );
    const stage = dialog.querySelector<HTMLElement>('.viewer-stage')!;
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
    expect(component.pan()).toEqual({ x: 20, y: 15 });

    clickButton(dialog, 'Actual size');
    fixture.detectChanges();
    expect(component.actualSize()).toBe(true);
    expect(dialog.querySelector('.viewer-image--actual')).not.toBeNull();
    clickButton(dialog, 'Fit to screen');
    fixture.detectChanges();
    expect(component.actualSize()).toBe(false);
    expect(component.zoom()).toBe(1);
    expect(component.pan()).toEqual({ x: 0, y: 0 });

    clickButton(dialog, 'Zoom out');
    expect(component.zoom()).toBe(0.75);
    component.setOverlayPosition(30);
  });

  it('pins the overlay reveal control above the scrolling image stage without starting pan', async () => {
    const fixture = await render({ mode: 'overlay' });
    const element = fixture.nativeElement as HTMLElement;
    const component = fixture.componentInstance;
    const dialog = element.querySelector<HTMLElement>('[data-testid="lightbox"]')!;
    const controls = dialog.querySelector<HTMLElement>('[data-testid="overlay-controls"]')!;
    const stage = dialog.querySelector<HTMLElement>('.viewer-stage')!;
    const ranges = dialog.querySelectorAll<HTMLInputElement>('input[type="range"]');
    const range = ranges[0];

    expect(ranges).toHaveLength(1);
    expect(controls.contains(range)).toBe(true);
    expect(stage.contains(range)).toBe(false);
    expect(controls.compareDocumentPosition(stage) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(controls.textContent).toContain('Overlay reveal');

    clickButton(dialog, 'Zoom in');
    fixture.detectChanges();
    range.dispatchEvent(
      new PointerEvent('pointerdown', {
        pointerId: 9,
        button: 0,
        pointerType: 'touch',
        clientX: 40,
        clientY: 10,
        bubbles: true,
      }),
    );
    range.dispatchEvent(
      new PointerEvent('pointermove', {
        pointerId: 9,
        pointerType: 'touch',
        clientX: 90,
        clientY: 10,
        bubbles: true,
      }),
    );
    range.dispatchEvent(
      new PointerEvent('pointerup', {
        pointerId: 9,
        pointerType: 'touch',
        clientX: 90,
        clientY: 10,
        bubbles: true,
      }),
    );
    expect(component.pan()).toEqual({ x: 0, y: 0 });

    range.value = '70';
    range.dispatchEvent(new Event('input', { bubbles: true }));
    fixture.detectChanges();
    expect(component.overlayPosition()).toBe(70);
    expect(component.pan()).toEqual({ x: 0, y: 0 });
    expect(dialog.querySelector<HTMLElement>('.overlay-layer--current')?.style.clipPath).toBe(
      'inset(0 0 0 70%)',
    );

    fixture.componentRef.setInput('mode', 'side-by-side');
    fixture.detectChanges();
    expect(dialog.querySelectorAll('input[type="range"]')).toHaveLength(0);
    expect(dialog.querySelector('[data-testid="overlay-controls"]')).toBeNull();
  });

  it('toggles blink with timers, honors reduced motion and cleans up timers on destroy', async () => {
    const fixture = await render();
    vi.useFakeTimers();
    const element = fixture.nativeElement as HTMLElement;
    const component = fixture.componentInstance;
    const dialog = element.querySelector<HTMLElement>('[data-testid="lightbox"]')!;
    const modes: ViewerMode[] = [];
    component.modeChange.subscribe((mode) => modes.push(mode));

    clickButton(dialog, 'Start blink');
    expect(modes).toEqual(['blink']);
    fixture.componentRef.setInput('mode', 'blink');
    fixture.detectChanges();
    expect(component.blinkOn()).toBe(true);
    expect(dialog.textContent).toContain('Showing baseline frame');
    vi.advanceTimersByTime(700);
    fixture.detectChanges();
    expect(component.blinkShowCurrent()).toBe(true);
    expect(dialog.textContent).toContain('Showing current frame');
    clickButton(dialog, 'Stop blink');
    fixture.detectChanges();
    expect(component.blinkOn()).toBe(false);

    const timersBeforeStart = vi.getTimerCount();
    clickButton(dialog, 'Start blink');
    expect(component.blinkOn()).toBe(true);
    expect(vi.getTimerCount()).toBeGreaterThan(timersBeforeStart);
    const timersBeforeDestroy = vi.getTimerCount();
    fixture.destroy();
    expect(vi.getTimerCount()).toBe(timersBeforeDestroy - 1);
    TestBed.resetTestingModule();

    const reduced = await render({ reducedMotion: true });
    const reducedDialog = (reduced.nativeElement as HTMLElement).querySelector<HTMLElement>(
      '[data-testid="lightbox"]',
    )!;
    const blinkButtons = Array.from(reducedDialog.querySelectorAll<HTMLButtonElement>('button'));
    const blinkButton = blinkButtons.find((button) =>
      button.textContent?.trim().startsWith('Start blink'),
    )!;
    expect(blinkButton.disabled).toBe(true);
    expect(reducedDialog.textContent).toContain(
      'Blink is disabled because reduced motion is preferred.',
    );
    reduced.componentInstance.toggleBlink();
    expect(reduced.componentInstance.blinkOn()).toBe(false);
  });

  it('tracks image dimensions, broken-image fallbacks and missing assets', async () => {
    const fixture = await render();
    const element = fixture.nativeElement as HTMLElement;
    const component = fixture.componentInstance;
    const dialog = element.querySelector<HTMLElement>('[data-testid="lightbox"]')!;
    component.onImageLoad(changed, 'previous', {
      target: { naturalWidth: 800, naturalHeight: 1200 },
    } as unknown as Event);
    component.onImageLoad(changed, 'current', {
      target: { naturalWidth: 800, naturalHeight: 1400 },
    } as unknown as Event);
    fixture.detectChanges();
    expect(dialog.textContent).toContain('Image dimensions differ');
    expect(dialog.textContent).toContain('800×1200px');
    expect(component.zoom()).toBe(1);

    component.onImageError(changed, 'previous');
    fixture.detectChanges();
    expect(dialog.textContent).toContain('Previous image unavailable');

    expect(component.isImageFailed(changed, 'previous')).toBe(true);
    component.onImageLoad(changed, 'previous', {
      target: { naturalWidth: 0, naturalHeight: 0 },
    } as unknown as Event);
    expect(component.isImageFailed(changed, 'previous')).toBe(false);
    component.onImageError(changed, 'previous');
    component.onImageError(changed, 'diff');
    fixture.componentRef.setInput('mode', 'diff');
    fixture.detectChanges();
    expect(dialog.textContent).toContain('Pixel-diff image unavailable');

    fixture.componentRef.setInput('entry', removedEntry);
    fixture.componentRef.setInput('entries', [removedEntry]);
    fixture.componentRef.setInput('mode', 'baseline');
    fixture.detectChanges();
    await fixture.whenStable();
    component.onImageError(removedEntry, 'previous');
    fixture.detectChanges();
    expect(dialog.textContent).toContain('Baseline image unavailable');
  });

  it('shows download links, copy state, mutable link context and fullscreen support', async () => {
    const requestFullscreen = vi.fn().mockRejectedValue(new Error('denied'));
    Object.defineProperty(HTMLElement.prototype, 'requestFullscreen', {
      configurable: true,
      value: requestFullscreen,
    });
    const fixture = await render({
      copyStatus: 'Screenshot link copied (latest report URL).',
      copyFallbackUrl: 'https://example.test/copy',
    });
    const element = fixture.nativeElement as HTMLElement;
    const dialog = element.querySelector<HTMLElement>('[data-testid="lightbox"]')!;
    expect(
      dialog.querySelector('a[download="web-dashboard-desktop-chrome-populated-current.png"]'),
    ).not.toBeNull();
    expect(
      dialog.querySelector('a[download="web-dashboard-desktop-chrome-populated-previous.png"]'),
    ).not.toBeNull();
    expect(
      dialog.querySelector('a[download="web-dashboard-desktop-chrome-populated-diff.png"]'),
    ).not.toBeNull();
    expect(dialog.textContent).toContain('Screenshot link copied (latest report URL).');
    expect(dialog.textContent).toContain('Copy manually: https://example.test/copy');
    expect(dialog.textContent).toContain('Latest report link — mutable');
    expect(dialog.textContent).toContain('run 101 · commit head456');

    clickButton(dialog, 'Full screen');
    await Promise.resolve();
    expect(requestFullscreen).toHaveBeenCalled();
    expect(requestFullscreen.mock.contexts[0]).toBe(dialog.querySelector('.lightbox-content'));
  });
});
