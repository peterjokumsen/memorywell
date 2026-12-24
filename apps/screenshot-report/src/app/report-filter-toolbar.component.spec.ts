import { ComponentFixture, TestBed } from '@angular/core/testing';
import { afterEach, describe, expect, it } from 'vitest';
import { ReportFilterToolbarComponent } from './report-filter-toolbar.component';
import { defaultFilters, type ReportFilters } from './report-filters';

async function render(
  overrides: {
    filters?: ReportFilters;
    appCounts?: { platform: 'web' | 'mobile'; app: string; count: number }[];
    activeChips?: { field: 'search' | 'platform' | 'app'; value: string; label: string }[];
    hasActiveFilters?: boolean;
    copyStatus?: string | null;
    copyFallbackUrl?: string | null;
    viewerOpen?: boolean;
    options?: {
      platforms: string[];
      apps: string[];
      devices: string[];
      states: string[];
      themes: ('light' | 'dark')[];
    };
  } = {},
): Promise<ComponentFixture<ReportFilterToolbarComponent>> {
  await TestBed.configureTestingModule({
    imports: [ReportFilterToolbarComponent],
  }).compileComponents();
  const fixture = TestBed.createComponent(ReportFilterToolbarComponent);
  fixture.componentRef.setInput('entriesCount', 12);
  fixture.componentRef.setInput('displayedCount', 5);
  fixture.componentRef.setInput('options', {
    platforms: ['web', 'mobile'],
    apps: ['web-dashboard'],
    devices: ['desktop-chrome'],
    states: ['populated'],
    themes: ['light', 'dark'],
    ...overrides.options,
  });
  fixture.componentRef.setInput('filters', overrides.filters ?? defaultFilters());
  fixture.componentRef.setInput(
    'appCounts',
    overrides.appCounts ?? [
      { platform: 'web', app: 'web-dashboard', count: 3 },
      { platform: 'mobile', app: 'mobile-app', count: 1 },
    ],
  );
  fixture.componentRef.setInput(
    'activeChips',
    overrides.activeChips ?? [{ field: 'search', value: 'desktop', label: 'Search: desktop' }],
  );
  fixture.componentRef.setInput('hasActiveFilters', overrides.hasActiveFilters ?? true);
  fixture.componentRef.setInput('sortKey', 'largest-change');
  fixture.componentRef.setInput('reportView', 'gallery');
  fixture.componentRef.setInput('runContextLabel', 'run 101 · commit head456');
  fixture.componentRef.setInput('copyStatus', overrides.copyStatus ?? null);
  fixture.componentRef.setInput('copyFallbackUrl', overrides.copyFallbackUrl ?? null);
  fixture.componentRef.setInput('viewerOpen', overrides.viewerOpen ?? false);
  fixture.detectChanges();
  return fixture;
}

afterEach(() => TestBed.resetTestingModule());

describe('ReportFilterToolbarComponent', () => {
  it('renders counts, view/sort state, menus, app chips, active chips and run context', async () => {
    const filters: ReportFilters = {
      ...defaultFilters(),
      search: 'desktop',
      platforms: ['web'],
      apps: ['web-dashboard'],
      devices: ['desktop-chrome'],
      states: ['populated'],
      themes: ['dark'],
      statuses: ['changed'],
    };
    const fixture = await render({
      filters,
      activeChips: [
        { field: 'search', value: 'desktop', label: 'Search: desktop' },
        { field: 'app', value: 'web-dashboard', label: 'App: web-dashboard' },
      ],
    });
    const element = fixture.nativeElement as HTMLElement;
    expect(element.textContent).toContain('Showing 5 of 12 screenshots');
    expect(
      element.querySelector('[data-testid="view-gallery"]')?.getAttribute('aria-pressed'),
    ).toBe('true');
    expect(fixture.componentInstance.sortKey()).toBe('largest-change');
    expect(
      Array.from(
        element.querySelectorAll<HTMLOptionElement>('[data-testid="sort-order"] option'),
      ).map((option) => option.textContent?.trim()),
    ).toContain('Largest change first');
    expect(element.querySelector<HTMLInputElement>('[data-testid="filter-search"]')?.value).toBe(
      'desktop',
    );
    const menus = Array.from(element.querySelectorAll<HTMLElement>('details.filter-menu'));
    expect(menus.map((menu) => menu.getAttribute('data-testid'))).toEqual([
      'filter-platform',
      'filter-app',
      'filter-device',
      'filter-state',
      'filter-theme',
      'filter-status',
    ]);
    expect(element.querySelector('[data-testid="filter-app"]')?.textContent).toContain(
      'web-dashboard',
    );
    expect(
      element.querySelector('[data-testid="filter-app"] .filter-option-count')?.textContent,
    ).toBe('3');
    expect(
      element.querySelector('[data-testid="filter-status"] .status-icon')?.textContent?.trim(),
    ).toBe('Δ');
    expect(element.querySelectorAll('.app-count-chip')).toHaveLength(2);
    expect(element.querySelector('.app-count-chip.is-active')?.textContent).toContain(
      'web-dashboard',
    );
    expect(element.querySelectorAll('[aria-label^="Remove "]')).toHaveLength(2);
    expect(element.textContent).toContain('Latest report link — mutable');
    expect(element.textContent).toContain('run 101 · commit head456');
  });

  it('emits view, sort, search, filter, chip, copy and reset actions', async () => {
    const fixture = await render({ appCounts: [], activeChips: [] });
    const element = fixture.nativeElement as HTMLElement;
    const events: unknown[] = [];
    const component = fixture.componentInstance;
    component.viewChange.subscribe((value) => events.push(['view', value]));
    component.sortChange.subscribe((value) => events.push(['sort', value]));
    component.searchChange.subscribe((value) => events.push(['search', value]));
    component.filterToggle.subscribe((value) => events.push(['filter', value]));
    component.copyViewLink.subscribe(() => events.push(['copy']));
    component.resetFilters.subscribe(() => events.push(['reset']));

    element.querySelector<HTMLButtonElement>('[data-testid="view-changes"]')!.click();
    const sort = element.querySelector<HTMLSelectElement>('[data-testid="sort-order"]')!;
    sort.value = 'status';
    sort.dispatchEvent(new Event('change'));
    const search = element.querySelector<HTMLInputElement>('[data-testid="filter-search"]')!;
    search.value = 'dashboard';
    search.dispatchEvent(new Event('input'));
    element
      .querySelector<HTMLButtonElement>('[data-testid="filter-platform"] input[value="web"]')!
      .dispatchEvent(new Event('change'));
    element.querySelector<HTMLButtonElement>('[data-testid="copy-view-link"]')!.click();
    element.querySelector<HTMLButtonElement>('[data-testid="clear-filters"]')!.click();

    expect(events).toEqual([
      ['view', 'changes'],
      ['sort', 'status'],
      ['search', 'dashboard'],
      ['filter', { field: 'platform', value: 'web' }],
      ['copy'],
      ['reset'],
    ]);
  });

  it('removes active chips, handles empty options and hides copy output while the viewer is open', async () => {
    const fixture = await render({
      options: { platforms: [], apps: [], devices: [], states: [], themes: [] },
      appCounts: [],
      activeChips: [{ field: 'search', value: 'desktop', label: 'Search: desktop' }],
      copyStatus: 'View link copied (latest report URL).',
      copyFallbackUrl: 'https://example.test/copy',
      viewerOpen: false,
    });
    const element = fixture.nativeElement as HTMLElement;
    expect(element.textContent).toContain('No platforms available');
    expect(element.textContent).toContain('No apps available');
    expect(element.textContent).toContain('No devices available');
    expect(element.textContent).toContain('No states available');
    expect(element.textContent).toContain('View link copied (latest report URL).');
    expect(element.textContent).toContain('Copy manually:');

    const removed: unknown[] = [];
    fixture.componentInstance.chipRemove.subscribe((chip) => removed.push(chip));
    element.querySelector<HTMLButtonElement>('[aria-label="Remove Search: desktop"]')!.click();
    expect(removed).toEqual([{ field: 'search', value: 'desktop', label: 'Search: desktop' }]);

    fixture.componentRef.setInput('viewerOpen', true);
    fixture.detectChanges();
    expect(element.textContent).not.toContain('View link copied (latest report URL).');
    expect(element.textContent).not.toContain('Copy manually:');

    fixture.componentRef.setInput('hasActiveFilters', false);
    fixture.detectChanges();
    expect(
      element.querySelector<HTMLButtonElement>('[data-testid="clear-filters"]')?.disabled,
    ).toBe(true);
  });
});
