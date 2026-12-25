import { ComponentFixture, TestBed } from '@angular/core/testing';
import { afterEach, describe, expect, it } from 'vitest';
import type { ScreenshotManifestEntry } from './manifest';
import {
  ReportScreenshotCardComponent,
  type CardOpenEvent,
} from './report-screenshot-card.component';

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

async function render(
  entry: ScreenshotManifestEntry,
): Promise<ComponentFixture<ReportScreenshotCardComponent>> {
  await TestBed.configureTestingModule({
    imports: [ReportScreenshotCardComponent],
  }).compileComponents();
  const fixture = TestBed.createComponent(ReportScreenshotCardComponent);
  fixture.componentRef.setInput('entry', entry);
  fixture.detectChanges();
  return fixture;
}

afterEach(() => TestBed.resetTestingModule());

describe('ReportScreenshotCardComponent', () => {
  it('renders changed comparison previews, metrics and explicit viewer modes', async () => {
    const fixture = await render(changed);
    const element = fixture.nativeElement as HTMLElement;
    const events: CardOpenEvent[] = [];
    fixture.componentInstance.open.subscribe((event) => events.push(event));
    expect(element.querySelectorAll('.compare-figure')).toHaveLength(3);
    expect(element.textContent).toContain('25 of 100 pixels changed (25.00%)');
    expect(element.textContent).toContain('Inspect comparison');
    const images = Array.from(element.querySelectorAll('img'));
    expect(images.every((image) => image.getAttribute('loading') === 'lazy')).toBe(true);

    element
      .querySelectorAll<HTMLButtonElement>('.compare-figure .image-button')
      .forEach((button) => button.click());
    element.querySelector<HTMLButtonElement>('.inspect-button')!.click();
    expect(events.map((event) => event.mode)).toEqual(['baseline', 'current', 'diff', undefined]);
    expect(events.every((event) => event.entry === changed)).toBe(true);
  });

  it('renders thumbnail cards for unchanged, new and removed entries and emits open', async () => {
    for (const status of ['unchanged', 'new', 'removed'] as const) {
      const entry: ScreenshotManifestEntry = {
        ...changed,
        status,
        images:
          status === 'removed'
            ? { previous: 'images/previous/web-dashboard/desktop-chrome/removed.png' }
            : { current: 'images/current/web-dashboard/desktop-chrome/state.png' },
        diffPixels: undefined,
        comparisonPixels: undefined,
      };
      const fixture = await render(entry);
      const element = fixture.nativeElement as HTMLElement;
      const events: CardOpenEvent[] = [];
      fixture.componentInstance.open.subscribe((event) => events.push(event));
      expect(element.querySelectorAll('.compare-figure')).toHaveLength(0);
      expect(element.querySelector('.status-badge')?.textContent).toContain(status);
      const thumbnail = element.querySelector<HTMLButtonElement>('.thumbnail-button');
      expect(thumbnail?.getAttribute('aria-label')).toContain('open viewer');
      thumbnail!.click();
      expect(events).toEqual([{ entry }]);
      expect(element.querySelector('img')?.getAttribute('loading')).toBe('lazy');
      TestBed.resetTestingModule();
    }
  });
});
