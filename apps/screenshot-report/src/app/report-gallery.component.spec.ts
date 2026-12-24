import { ComponentFixture, TestBed } from '@angular/core/testing';
import { afterEach, describe, expect, it } from 'vitest';
import type { ScreenshotManifestEntry } from './manifest';
import type { ReportAppGroup } from './report-filters';
import { ReportGalleryComponent } from './report-gallery.component';

const entries: ScreenshotManifestEntry[] = [
  {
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
  },
  {
    platform: 'web',
    app: 'web-dashboard',
    device: 'pixel-7',
    state: 'empty',
    status: 'unchanged',
    images: { current: 'images/current/web-dashboard/pixel-7/empty.png' },
  },
];

const groups: ReportAppGroup[] = [
  {
    platform: 'web',
    app: 'web-dashboard',
    devices: [
      { device: 'desktop-chrome', entries: [entries[0]] },
      { device: 'pixel-7', entries: [entries[1]] },
    ],
    entries,
  },
];

async function render(
  inputs: {
    groups?: readonly ReportAppGroup[];
    collapsedGroups?: ReadonlySet<string>;
    reportView?: 'matrix' | 'gallery' | 'changes';
    changeCount?: number;
    unchangedCount?: number;
    showUnchangedInChanges?: boolean;
  } = {},
): Promise<ComponentFixture<ReportGalleryComponent>> {
  await TestBed.configureTestingModule({ imports: [ReportGalleryComponent] }).compileComponents();
  const fixture = TestBed.createComponent(ReportGalleryComponent);
  fixture.componentRef.setInput('groups', inputs.groups ?? groups);
  fixture.componentRef.setInput('collapsedGroups', inputs.collapsedGroups ?? new Set<string>());
  fixture.componentRef.setInput('reportView', inputs.reportView ?? 'gallery');
  fixture.componentRef.setInput('changeCount', inputs.changeCount ?? 1);
  fixture.componentRef.setInput('unchangedCount', inputs.unchangedCount ?? 1);
  fixture.componentRef.setInput('showUnchangedInChanges', inputs.showUnchangedInChanges ?? false);
  fixture.detectChanges();
  return fixture;
}

afterEach(() => TestBed.resetTestingModule());

describe('ReportGalleryComponent', () => {
  it('renders groups, device subsections, counts and emits collapse and open events', async () => {
    const fixture = await render();
    const element = fixture.nativeElement as HTMLElement;
    expect(element.querySelectorAll('.report-group')).toHaveLength(1);
    expect(element.querySelectorAll('.device-group')).toHaveLength(2);
    expect(element.querySelectorAll('mw-report-screenshot-card')).toHaveLength(2);
    expect(element.querySelectorAll('.entry-card')).toHaveLength(2);
    const toggle = element.querySelector<HTMLButtonElement>('.group-toggle')!;
    expect(toggle.getAttribute('aria-expanded')).toBe('true');
    expect(toggle.getAttribute('aria-controls')).toBe('report-group-web-web-dashboard');

    const collapsed: unknown[] = [];
    fixture.componentInstance.groupToggle.subscribe((event) => collapsed.push(event));
    toggle.click();
    expect(collapsed).toEqual([{ platform: 'web', app: 'web-dashboard' }]);

    const opened: unknown[] = [];
    fixture.componentInstance.openEntry.subscribe((event) => opened.push(event));
    element.querySelector<HTMLButtonElement>('.inspect-button')!.click();
    expect(opened).toEqual([{ entry: entries[0] }]);
  });

  it('honors collapsed groups and renders changes summary with unchanged toggle', async () => {
    const fixture = await render({
      collapsedGroups: new Set(['web/web-dashboard']),
      reportView: 'changes',
      showUnchangedInChanges: false,
    });
    const element = fixture.nativeElement as HTMLElement;
    expect(element.querySelector('.group-toggle')?.getAttribute('aria-expanded')).toBe('false');
    expect(element.querySelector<HTMLElement>('#report-group-web-web-dashboard')?.hidden).toBe(
      true,
    );
    expect(element.textContent).toContain('1 changed/new/removed screenshot');
    expect(
      element.querySelector('[data-testid="unchanged-toggle"]')?.getAttribute('aria-expanded'),
    ).toBe('false');
    expect(element.querySelector('.report-groups')?.id).toBe('changes-unchanged');

    const toggled: number[] = [];
    fixture.componentInstance.toggleUnchanged.subscribe(() => toggled.push(1));
    element.querySelector<HTMLButtonElement>('[data-testid="unchanged-toggle"]')!.click();
    expect(toggled).toEqual([1]);
  });

  it('shows distinct empty states for gallery and changes views', async () => {
    const gallery = await render({ groups: [] });
    expect(gallery.nativeElement.textContent).toContain(
      'No screenshots match the current filters.',
    );
    TestBed.resetTestingModule();
    const changes = await render({ groups: [], reportView: 'changes', changeCount: 0 });
    expect(changes.nativeElement.textContent).toContain(
      'No changed, new or removed screenshots match the current filters. Unchanged matches stay collapsed above.',
    );
    expect(changes.nativeElement.querySelector('[data-testid="unchanged-toggle"]')).not.toBeNull();
  });
});
