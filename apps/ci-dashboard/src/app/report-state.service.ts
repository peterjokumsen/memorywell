import { Injectable, computed, inject, signal } from '@angular/core';
import {
  SCREENSHOT_STATUSES,
  summarizeEntries,
  type ScreenshotManifest,
  type ScreenshotManifestEntry,
  type ScreenshotStatus,
} from './manifest';
import { ReportDataService } from './report-data.service';
import { sameEntry } from './report-display';
import {
  ALL_FILTER,
  SCREENSHOT_THEMES,
  activeFilterChips,
  defaultFilters,
  filterEntries,
  filterOptions,
  filteredAppCounts,
  groupEntries,
  groupEntriesByApp,
  hasActiveFilters,
  type ActiveFilterChip,
  type AppCount,
  type FilterField,
  type ReportAppGroup,
  type ReportFilters,
  type ScreenshotTheme,
} from './report-filters';
import { buildMatrixGroups, isMatrixSuitable, type MatrixGroup } from './report-matrix';
import {
  REPORT_SORT_OPTIONS,
  sortEntries,
  sortOptionLabel,
  type ReportSortKey,
} from './report-metrics';
import { resolveReportOverview } from './report-provenance';
import {
  REPORT_VIEWS,
  parseReportUrlState,
  serializeReportUrlState,
  type ReportUrlSnapshot,
  type ReportView,
  type ViewerMode,
} from './report-url';
import { defaultViewerMode, isViewerModeAvailable } from './report-viewer';

function singleListPatch(
  field: 'platform' | 'app' | 'device' | 'state',
  value: string,
): Partial<ReportFilters> {
  const values = value === ALL_FILTER ? [] : [value];
  switch (field) {
    case 'platform':
      return { platforms: values };
    case 'app':
      return { apps: values };
    case 'device':
      return { devices: values };
    case 'state':
      return { states: values };
  }
}

function singleThemePatch(value: string): Partial<ReportFilters> | null {
  if (value === ALL_FILTER) return { themes: [] };
  if (!(SCREENSHOT_THEMES as readonly string[]).includes(value)) return null;
  return { themes: [value as ScreenshotTheme] };
}

function singleStatusPatch(value: string): Partial<ReportFilters> | null {
  if (value === ALL_FILTER) return { statuses: [] };
  if (value === 'attention') return { statuses: ['changed', 'new', 'removed'] };
  if (!(SCREENSHOT_STATUSES as readonly string[]).includes(value)) return null;
  return { statuses: [value as ScreenshotStatus] };
}

function singleFilterPatch(field: FilterField, value: string): Partial<ReportFilters> | null {
  switch (field) {
    case 'platform':
    case 'app':
    case 'device':
    case 'state':
      return singleListPatch(field, value);
    case 'theme':
      return singleThemePatch(value);
    case 'status':
      return singleStatusPatch(value);
  }
}

@Injectable()
export class ReportStateService {
  private readonly reportData = inject(ReportDataService);

  readonly manifest = signal<ScreenshotManifest | null>(null);
  readonly loading = signal(true);
  readonly error = signal<string | null>(null);
  readonly filters = signal<ReportFilters>(defaultFilters());
  readonly sortKey = signal<ReportSortKey>('default');
  readonly reportView = signal<ReportView>('gallery');
  readonly showUnchangedInChanges = signal(false);
  readonly collapsedGroups = signal<ReadonlySet<string>>(new Set());
  readonly urlNotices = signal<readonly string[]>([]);
  readonly copyStatus = signal<string | null>(null);
  readonly copyFallbackUrl = signal<string | null>(null);
  readonly viewerEntry = signal<ScreenshotManifestEntry | null>(null);
  readonly viewerMode = signal<ViewerMode>('side-by-side');
  readonly reducedMotion = signal(false);

  readonly entries = computed(() => this.manifest()?.entries ?? []);
  readonly summary = computed(() => summarizeEntries(this.entries()));
  readonly overview = computed(() => {
    const current = this.manifest();
    return current ? resolveReportOverview(current) : null;
  });
  readonly options = computed(() => filterOptions(this.entries(), this.manifest()?.expected));
  readonly filteredEntries = computed(() =>
    filterEntries(this.entries(), this.filters(), this.manifest()?.expected),
  );
  readonly visibleEntries = computed(() => sortEntries(this.filteredEntries(), this.sortKey()));
  readonly changeEntries = computed(() =>
    this.visibleEntries().filter((entry) => entry.status !== 'unchanged'),
  );
  readonly unchangedEntries = computed(() =>
    this.visibleEntries().filter((entry) => entry.status === 'unchanged'),
  );
  readonly viewEntries = computed(() =>
    this.reportView() === 'changes' && !this.showUnchangedInChanges()
      ? this.changeEntries()
      : this.visibleEntries(),
  );
  readonly orderedGalleryEntries = computed(() => {
    if (this.sortKey() !== 'default') return this.viewEntries();
    return groupEntries(this.viewEntries()).flatMap((group) => group.entries);
  });
  readonly galleryGroups = computed<ReportAppGroup[]>(() =>
    groupEntriesByApp(this.orderedGalleryEntries()),
  );
  readonly displayedCount = computed(() => this.filteredEntries().length);
  readonly appCounts = computed<AppCount[]>(() =>
    filteredAppCounts(this.entries(), this.filters(), this.manifest()?.expected),
  );
  readonly activeChips = computed<ActiveFilterChip[]>(() => activeFilterChips(this.filters()));
  readonly matrixGroups = computed<MatrixGroup[]>(() => {
    const manifest = this.manifest();
    return manifest ? buildMatrixGroups(manifest, this.filters()) : [];
  });
  readonly viewerEntries = computed(() =>
    this.reportView() === 'changes' && !this.showUnchangedInChanges()
      ? this.changeEntries()
      : this.visibleEntries(),
  );
  readonly hasActiveFilters = computed(() => hasActiveFilters(this.filters()));
  readonly viewerIndex = computed(() => {
    const entry = this.viewerEntry();
    if (!entry) return -1;
    return this.viewerEntries().findIndex((candidate) => sameEntry(candidate, entry));
  });
  readonly canNavigate = computed(() => this.viewerEntries().length > 1);
  readonly runContextLabel = computed(() => {
    const returnValue = this.manifest()?.current ?? this.manifest()?.capture?.run ?? null;
    const parts: string[] = [];
    if (returnValue?.runId !== undefined) parts.push(`run ${returnValue.runId}`);
    if (returnValue?.commit) parts.push(`commit ${returnValue.commit}`);
    if (returnValue?.branch) parts.push(`ref ${returnValue.branch}`);
    if (returnValue?.pullRequest) parts.push(`PR #${returnValue.pullRequest}`);
    return parts.length > 0 ? parts.join(' · ') : 'run/commit context unavailable';
  });

  private lastFocusedElement: HTMLElement | null = null;
  private readonly handlePopState = (): void => {
    if (this.manifest()) {
      this.restoreFromLocation();
    }
  };

  constructor() {
    if (typeof window !== 'undefined') {
      if (typeof window.matchMedia === 'function') {
        this.reducedMotion.set(window.matchMedia('(prefers-reduced-motion: reduce)').matches);
      }
      window.addEventListener('popstate', this.handlePopState);
    }
  }

  destroy(): void {
    if (typeof window !== 'undefined') {
      window.removeEventListener('popstate', this.handlePopState);
    }
  }

  async load(): Promise<void> {
    this.loading.set(true);
    this.error.set(null);
    try {
      const manifest = await this.reportData.load();
      this.manifest.set(manifest);
      this.restoreFromLocation();
    } catch (error) {
      this.error.set(
        error instanceof Error ? error.message : 'Could not load screenshot manifest.',
      );
    } finally {
      this.loading.set(false);
    }
  }

  /**
   * Loads the screenshot manifest when present. CI dashboard-only report
   * directories intentionally omit manifest.json; legacy screenshot reports
   * continue to load unchanged while malformed/HTTP errors remain explicit.
   */
  async loadOptional(): Promise<void> {
    this.loading.set(true);
    this.error.set(null);
    try {
      const manifest = await this.reportData.load();
      this.manifest.set(manifest);
      this.restoreFromLocation();
    } catch (error) {
      const message =
        error instanceof Error ? error.message : 'Could not load screenshot manifest.';
      if (message.startsWith('Could not load screenshot manifest (404)')) {
        this.manifest.set(null);
        this.error.set(null);
      } else {
        this.error.set(message);
      }
    } finally {
      this.loading.set(false);
    }
  }

  updateFilter(field: FilterField, value: string): void {
    const patch = singleFilterPatch(field, value.trim());
    if (patch) {
      this.filters.update((current) => ({ ...current, ...patch }));
    }
    this.syncUrl('push');
  }

  toggleFilter(field: FilterField, value: string): void {
    this.filters.update((current) => {
      switch (field) {
        case 'platform':
          return { ...current, platforms: this.toggleValue(current.platforms, value) };
        case 'app':
          return { ...current, apps: this.toggleValue(current.apps, value) };
        case 'device':
          return { ...current, devices: this.toggleValue(current.devices, value) };
        case 'state':
          return { ...current, states: this.toggleValue(current.states, value) };
        case 'theme': {
          if (!(SCREENSHOT_THEMES as readonly string[]).includes(value)) return current;
          return {
            ...current,
            themes: this.toggleValue(current.themes, value as ScreenshotTheme),
          };
        }
        case 'status': {
          if (!(SCREENSHOT_STATUSES as readonly string[]).includes(value)) return current;
          return {
            ...current,
            statuses: this.toggleValue(current.statuses, value as ScreenshotStatus),
          };
        }
      }
    });
    this.syncUrl('push');
  }

  updateSearch(value: string): void {
    this.filters.update((current) => ({ ...current, search: value }));
    this.syncUrl('replace');
  }

  removeActiveFilter(chip: ActiveFilterChip): void {
    if (chip.field === 'search') {
      this.filters.update((current) => ({ ...current, search: '' }));
    } else {
      this.filters.update((current) => this.removeFilterValue(current, chip.field, chip.value));
    }
    this.syncUrl('push');
  }

  isFilterSelected(field: FilterField, value: string): boolean {
    return this.filterFieldValues(field).includes(value);
  }

  filterSelectionLabel(field: FilterField): string {
    const values = this.filterFieldValues(field);
    if (values.length === 0) return 'All';
    if (values.length === 1) return values[0];
    return `${values.length} selected`;
  }

  appCountForApp(app: string): number {
    return this.appCounts()
      .filter((item) => item.app === app)
      .reduce((total, item) => total + item.count, 0);
  }

  toggleGroup(platform: string, app: string): void {
    const key = `${platform}/${app}`;
    this.collapsedGroups.update((current) => {
      const next = new Set(current);
      if (next.has(key)) {
        next.delete(key);
      } else {
        next.add(key);
      }
      return next;
    });
  }

  isGroupCollapsed(platform: string, app: string): boolean {
    return this.collapsedGroups().has(`${platform}/${app}`);
  }

  toggleUnchangedInChanges(): void {
    this.showUnchangedInChanges.update((value) => !value);
  }

  resetFilters(): void {
    this.filters.set(defaultFilters());
    this.syncUrl('push');
  }

  updateSort(value: string): void {
    if ((REPORT_SORT_OPTIONS as readonly string[]).includes(value)) {
      this.sortKey.set(value as ReportSortKey);
      this.syncUrl('push');
    }
  }

  updateView(value: string): void {
    if (!(REPORT_VIEWS as readonly string[]).includes(value)) return;
    this.reportView.set(value as ReportView);
    this.syncUrl('push');
  }

  viewLabel(view: ReportView): string {
    switch (view) {
      case 'matrix':
        return 'Matrix';
      case 'gallery':
        return 'Gallery';
      case 'changes':
        return 'Changes';
    }
  }

  toggleStatusFilter(status: ScreenshotStatus): void {
    this.filters.update((current) => {
      const isOnlySelected = current.statuses.length === 1 && current.statuses[0] === status;
      return { ...current, statuses: isOnlySelected ? [] : [status] };
    });
    this.syncUrl('push');
  }

  selectTotalFilter(): void {
    this.filters.update((current) => ({ ...current, statuses: [] }));
    this.syncUrl('push');
  }

  isStatusSelected(status: ScreenshotStatus): boolean {
    return this.filters().statuses.includes(status);
  }

  isTotalSelected(): boolean {
    return this.filters().statuses.length === 0;
  }

  sortLabel(sortKey: ReportSortKey): string {
    return sortOptionLabel(sortKey);
  }

  openEntry(entry: ScreenshotManifestEntry, preferredMode?: ViewerMode): void {
    const active = typeof document !== 'undefined' ? document.activeElement : null;
    this.lastFocusedElement = active instanceof HTMLElement ? active : null;
    this.showEntry(entry, preferredMode, true);
  }

  closeViewer(): void {
    this.resetViewerState();
    const target = this.lastFocusedElement;
    this.lastFocusedElement = null;
    if (target) {
      queueMicrotask(() => target.focus());
    }
    this.syncUrl('replace');
  }

  stepViewer(delta: number): void {
    const entries = this.viewerEntries();
    if (entries.length < 2) return;
    const current = this.viewerEntry();
    const currentIndex = current
      ? entries.findIndex((candidate) => sameEntry(candidate, current))
      : -1;
    const nextIndex = this.nextViewerIndex(entries.length, currentIndex, delta);
    this.showEntry(entries[nextIndex], undefined, true);
  }

  setViewerMode(mode: ViewerMode): void {
    const entry = this.viewerEntry();
    if (!entry || !this.isModeAvailable(entry, mode)) return;
    this.viewerMode.set(mode);
    this.syncUrl('replace');
  }

  isModeAvailable(entry: ScreenshotManifestEntry, mode: ViewerMode): boolean {
    return isViewerModeAvailable(entry, mode, this.reducedMotion());
  }

  async copyFilteredViewLink(): Promise<void> {
    await this.copyReportLink(false, 'View link copied (latest report URL).');
  }

  async copyScreenshotLink(): Promise<void> {
    if (!this.viewerEntry()) return;
    await this.copyReportLink(true, 'Screenshot link copied (latest report URL).');
  }

  private async copyReportLink(includeScreenshot: boolean, successMessage: string): Promise<void> {
    const url = this.buildShareableUrl(includeScreenshot);
    try {
      if (typeof navigator === 'undefined' || !navigator.clipboard?.writeText) {
        throw new Error('Clipboard API is unavailable.');
      }
      await navigator.clipboard.writeText(url);
      this.copyStatus.set(successMessage);
      this.copyFallbackUrl.set(null);
    } catch {
      this.copyStatus.set('Copy unavailable — use this link manually.');
      this.copyFallbackUrl.set(url);
    }
  }

  private showEntry(
    entry: ScreenshotManifestEntry,
    preferredMode?: ViewerMode,
    syncUrl = false,
  ): void {
    this.viewerEntry.set(entry);
    const mode =
      preferredMode && this.isModeAvailable(entry, preferredMode)
        ? preferredMode
        : defaultViewerMode(entry);
    this.viewerMode.set(mode);
    if (syncUrl) {
      this.syncUrl('push');
    }
  }

  private resetViewerState(): void {
    this.viewerEntry.set(null);
  }

  private nextViewerIndex(length: number, currentIndex: number, delta: number): number {
    if (currentIndex < 0) {
      if (delta > 0) return 0;
      return length - 1;
    }
    return (currentIndex + delta + length) % length;
  }

  private toggleValue<T extends string>(values: readonly T[], value: T): T[] {
    return values.includes(value)
      ? values.filter((candidate) => candidate !== value)
      : [...values, value];
  }

  private removeFilterValue(filters: ReportFilters, field: FilterField, value: string) {
    switch (field) {
      case 'platform':
        return { ...filters, platforms: filters.platforms.filter((item) => item !== value) };
      case 'app':
        return { ...filters, apps: filters.apps.filter((item) => item !== value) };
      case 'device':
        return { ...filters, devices: filters.devices.filter((item) => item !== value) };
      case 'state':
        return { ...filters, states: filters.states.filter((item) => item !== value) };
      case 'theme':
        return {
          ...filters,
          themes: filters.themes.filter((item) => item !== value),
        };
      case 'status':
        return {
          ...filters,
          statuses: filters.statuses.filter((item) => item !== value),
        };
    }
  }

  private filterFieldValues(field: FilterField): readonly string[] {
    const current = this.filters();
    switch (field) {
      case 'platform':
        return current.platforms;
      case 'app':
        return current.apps;
      case 'device':
        return current.devices;
      case 'state':
        return current.states;
      case 'theme':
        return current.themes;
      case 'status':
        return current.statuses;
    }
  }

  private urlSnapshot(includeScreenshot: boolean): ReportUrlSnapshot {
    const entry = includeScreenshot ? this.viewerEntry() : null;
    return {
      filters: this.filters(),
      sortKey: this.sortKey(),
      view: this.reportView(),
      screenshot: entry
        ? {
            platform: entry.platform,
            app: entry.app,
            device: entry.device,
            state: entry.state,
          }
        : null,
      viewerMode: entry ? this.viewerMode() : null,
    };
  }

  private buildShareableUrl(includeScreenshot: boolean): string {
    if (typeof window === 'undefined') return '';
    const url = new URL(window.location.href);
    url.search = serializeReportUrlState(this.urlSnapshot(includeScreenshot), this.defaultView());
    url.hash = '';
    return url.toString();
  }

  private syncUrl(mode: 'push' | 'replace'): void {
    if (typeof window === 'undefined' || typeof window.history?.pushState !== 'function') return;
    const search = serializeReportUrlState(this.urlSnapshot(true), this.defaultView());
    if (window.location.search === search) return;
    const url = new URL(window.location.href);
    url.search = search;
    url.hash = '';
    const target = `${url.pathname}${url.search}`;
    if (mode === 'push') {
      window.history.pushState(null, '', target);
    } else {
      window.history.replaceState(null, '', target);
    }
    this.urlNotices.set([]);
  }

  private defaultView(): ReportView {
    return isMatrixSuitable(this.manifest()) ? 'matrix' : 'gallery';
  }

  private restoreFromLocation(): void {
    if (typeof window === 'undefined') return;
    const hasViewParam = new URLSearchParams(window.location.search).has('view');
    const parsed = parseReportUrlState(window.location.search, {
      entries: this.entries(),
      options: this.options(),
    });
    this.filters.set(parsed.filters);
    this.sortKey.set(parsed.sortKey);
    this.reportView.set(hasViewParam ? parsed.view : this.defaultView());
    const notices = [...parsed.notices];
    if (parsed.screenshotEntry) {
      const selected = parsed.screenshotEntry;
      if (!this.viewerEntries().some((entry) => sameEntry(entry, selected))) {
        notices.push('Linked screenshot is hidden by the active filters or view.');
      }
      let mode = parsed.viewerMode ?? undefined;
      if (parsed.viewerMode && !this.isModeAvailable(selected, parsed.viewerMode)) {
        notices.push(
          `Viewer mode "${parsed.viewerMode}" is unavailable for this screenshot; using the default comparison mode.`,
        );
        mode = undefined;
      }
      this.showEntry(selected, mode, false);
    } else {
      this.resetViewerState();
      this.lastFocusedElement = null;
    }
    this.urlNotices.set(notices);
  }
}
