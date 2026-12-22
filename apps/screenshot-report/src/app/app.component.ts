import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  HostListener,
  OnDestroy,
  OnInit,
  computed,
  inject,
  signal,
  viewChild,
} from '@angular/core';
import {
  SCREENSHOT_STATUSES,
  summarizeEntries,
  type ScreenshotManifest,
  type ScreenshotManifestEntry,
  type ScreenshotStatus,
} from './manifest';
import { ReportDataService } from './report-data.service';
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
  type ReportFilters,
  type ScreenshotTheme,
} from './report-filters';
import { buildMatrixGroups, isMatrixSuitable, type MatrixGroup } from './report-matrix';
import {
  REPORT_SORT_OPTIONS,
  metricLabel,
  sortEntries,
  sortOptionLabel,
  type ReportSortKey,
} from './report-metrics';
import { displayRunValue, resolveReportOverview, safeRunUrl } from './report-provenance';
import {
  REPORT_THEME_PREFERENCES,
  applyReportTheme,
  getSystemReportTheme,
  persistReportTheme,
  readStoredReportTheme,
  resolveReportTheme,
  watchSystemReportTheme,
  type ReportThemePreference,
  type ResolvedReportTheme,
} from './report-theme';
import {
  REPORT_VIEWS,
  VIEWER_MODES,
  parseReportUrlState,
  serializeReportUrlState,
  type ReportUrlSnapshot,
  type ReportView,
  type ViewerMode,
} from './report-url';

type ImageKind = 'previous' | 'current' | 'diff';

interface ImageDimensions {
  width: number;
  height: number;
}

const BLINK_INTERVAL_MS = 700;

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

@Component({
  selector: 'mw-screenshot-report-root',
  standalone: true,
  templateUrl: './app.component.html',
  styleUrl: './app.component.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class AppComponent implements OnInit, OnDestroy {
  private readonly reportData = inject(ReportDataService);
  private readonly viewerDialog = viewChild<ElementRef<HTMLElement>>('viewerDialog');

  readonly allFilter = ALL_FILTER;
  readonly viewerModes = VIEWER_MODES;
  readonly reportViews = REPORT_VIEWS;
  readonly themePreferences = REPORT_THEME_PREFERENCES;
  readonly screenshotStatuses = SCREENSHOT_STATUSES;
  readonly sortOptions = REPORT_SORT_OPTIONS;
  readonly safeRunUrl = safeRunUrl;
  readonly displayRunValue = displayRunValue;
  readonly manifest = signal<ScreenshotManifest | null>(null);
  readonly loading = signal(true);
  readonly error = signal<string | null>(null);
  readonly themePreference = signal<ReportThemePreference>('system');
  readonly resolvedReportTheme = signal<ResolvedReportTheme>('light');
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
  readonly overlayPosition = signal(50);
  readonly zoom = signal(1);
  readonly pan = signal({ x: 0, y: 0 });
  readonly actualSize = signal(false);
  readonly blinkOn = signal(false);
  readonly blinkShowCurrent = signal(false);
  readonly reducedMotion = signal(false);
  readonly failedImages = signal<ReadonlySet<string>>(new Set());
  readonly imageDimensions = signal<Readonly<Record<string, ImageDimensions>>>({});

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
  readonly galleryGroups = computed(() => groupEntriesByApp(this.orderedGalleryEntries()));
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
    return this.viewerEntries().findIndex((candidate) => this.sameEntry(candidate, entry));
  });
  readonly canNavigate = computed(() => this.viewerEntries().length > 1);
  readonly viewerTransform = computed(
    () => `translate(${this.pan().x}px, ${this.pan().y}px) scale(${this.zoom()})`,
  );
  readonly overlayClipPath = computed(
    () => `inset(0 0 0 ${Math.min(100, Math.max(0, this.overlayPosition()))}%)`,
  );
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
  private blinkTimer: ReturnType<typeof setInterval> | null = null;
  private panPointerId: number | null = null;
  private panOrigin = { x: 0, y: 0, panX: 0, panY: 0 };
  private stopThemeWatch: (() => void) | null = null;
  private readonly handlePopState = (): void => {
    if (this.manifest()) {
      this.restoreFromLocation();
    }
  };

  ngOnInit(): void {
    if (typeof window !== 'undefined' && typeof window.matchMedia === 'function') {
      this.reducedMotion.set(window.matchMedia('(prefers-reduced-motion: reduce)').matches);
    }
    this.initializeTheme();
    if (typeof window !== 'undefined') {
      window.addEventListener('popstate', this.handlePopState);
    }
    void this.load();
  }

  ngOnDestroy(): void {
    this.stopBlink();
    this.stopThemeWatch?.();
    this.stopThemeWatch = null;
    if (typeof window !== 'undefined') {
      window.removeEventListener('popstate', this.handlePopState);
    }
  }

  setThemePreference(preference: ReportThemePreference): void {
    if (!(REPORT_THEME_PREFERENCES as readonly string[]).includes(preference)) return;
    this.themePreference.set(preference);
    persistReportTheme(preference);
    this.applyCurrentTheme();
  }

  themePreferenceLabel(preference: ReportThemePreference): string {
    switch (preference) {
      case 'system':
        return 'System';
      case 'light':
        return 'Light';
      case 'dark':
        return 'Dark';
    }
  }

  statusIcon(status: string): string {
    switch (status) {
      case 'changed':
        return 'Δ';
      case 'new':
        return '+';
      case 'removed':
        return '−';
      case 'unchanged':
        return '=';
      case 'expected-missing':
      case 'missing':
        return '?';
      case 'failed':
        return '!';
      case 'not-run':
        return '·';
      case 'not-applicable':
        return '—';
      case 'unsupported':
        return '×';
      case 'unknown':
        return '?';
      case 'not-present':
        return '○';
      default:
        return '•';
    }
  }

  @HostListener('document:keydown.escape')
  onEscape(): void {
    if (this.viewerEntry()) {
      this.closeViewer();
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

  groupKey(platform: string, app: string): string {
    return `${platform}/${app}`;
  }

  groupPanelId(platform: string, app: string): string {
    const slug = `${platform}-${app}`.replace(/[^a-z0-9-]+/gi, '-').toLowerCase();
    return `report-group-${slug}`;
  }

  toggleGroup(platform: string, app: string): void {
    const key = this.groupKey(platform, app);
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
    return this.collapsedGroups().has(this.groupKey(platform, app));
  }

  toggleUnchangedInChanges(): void {
    this.showUnchangedInChanges.update((value) => !value);
  }

  resetFilters(): void {
    this.filters.set(defaultFilters());
    this.syncUrl('push');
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

  metricText(entry: ScreenshotManifestEntry): string {
    return metricLabel(entry);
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
      ? entries.findIndex((candidate) => this.sameEntry(candidate, current))
      : -1;
    const nextIndex = this.nextViewerIndex(entries.length, currentIndex, delta);
    this.showEntry(entries[nextIndex], undefined, true);
  }

  private nextViewerIndex(length: number, currentIndex: number, delta: number): number {
    if (currentIndex < 0) {
      if (delta > 0) return 0;
      return length - 1;
    }
    return (currentIndex + delta + length) % length;
  }

  setViewerMode(mode: ViewerMode): void {
    const entry = this.viewerEntry();
    if (!entry || !this.isModeAvailable(entry, mode)) return;
    if (mode !== 'blink') this.stopBlink();
    this.viewerMode.set(mode);
    this.syncUrl('replace');
  }

  toggleBlink(): void {
    const entry = this.viewerEntry();
    if (!entry || !this.isModeAvailable(entry, 'blink') || this.reducedMotion()) return;
    if (this.blinkOn()) {
      this.stopBlink();
      return;
    }
    this.viewerMode.set('blink');
    this.blinkOn.set(true);
    this.blinkShowCurrent.set(false);
    this.blinkTimer = setInterval(() => {
      this.blinkShowCurrent.update((value) => !value);
    }, BLINK_INTERVAL_MS);
    this.syncUrl('replace');
  }

  stopBlink(): void {
    if (this.blinkTimer !== null) {
      clearInterval(this.blinkTimer);
      this.blinkTimer = null;
    }
    this.blinkOn.set(false);
    this.blinkShowCurrent.set(false);
  }

  setOverlayPosition(value: string | number): void {
    const parsed = Number(value);
    if (!Number.isFinite(parsed)) return;
    this.overlayPosition.set(Math.min(100, Math.max(0, parsed)));
  }

  zoomIn(): void {
    this.actualSize.set(false);
    this.zoom.update((value) => Math.min(4, Math.round((value + 0.25) * 100) / 100));
  }

  zoomOut(): void {
    this.actualSize.set(false);
    this.zoom.update((value) => Math.max(0.25, Math.round((value - 0.25) * 100) / 100));
  }

  resetZoom(): void {
    this.actualSize.set(false);
    this.zoom.set(1);
    this.pan.set({ x: 0, y: 0 });
  }

  toggleActualSize(): void {
    this.actualSize.update((value) => !value);
    this.zoom.set(1);
    this.pan.set({ x: 0, y: 0 });
  }

  requestFullScreen(): void {
    const element = this.viewerDialog()?.nativeElement;
    if (element?.requestFullscreen) {
      void element.requestFullscreen().catch(() => undefined);
    }
  }

  startPan(event: PointerEvent): void {
    if (event.button !== 0 || this.zoom() <= 1) return;
    this.panPointerId = event.pointerId;
    this.panOrigin = {
      x: event.clientX,
      y: event.clientY,
      panX: this.pan().x,
      panY: this.pan().y,
    };
    (event.currentTarget as HTMLElement | null)?.setPointerCapture?.(event.pointerId);
  }

  movePan(event: PointerEvent): void {
    if (this.panPointerId !== event.pointerId) return;
    this.pan.set({
      x: this.panOrigin.panX + event.clientX - this.panOrigin.x,
      y: this.panOrigin.panY + event.clientY - this.panOrigin.y,
    });
  }

  endPan(event: PointerEvent): void {
    if (this.panPointerId !== event.pointerId) return;
    this.panPointerId = null;
  }

  onImageLoad(entry: ScreenshotManifestEntry, kind: ImageKind, event: Event): void {
    const img = event.target as HTMLImageElement | null;
    if (!img) return;
    const key = this.imageKey(entry, kind);
    if (img.naturalWidth > 0 && img.naturalHeight > 0) {
      this.imageDimensions.update((dimensions) => ({
        ...dimensions,
        [key]: { width: img.naturalWidth, height: img.naturalHeight },
      }));
    }
    this.clearImageFailure(key);
  }

  onImageError(entry: ScreenshotManifestEntry, kind: ImageKind): void {
    this.markImageFailure(this.imageKey(entry, kind));
  }

  isImageFailed(entry: ScreenshotManifestEntry, kind: ImageKind): boolean {
    return this.failedImages().has(this.imageKey(entry, kind));
  }

  effectiveViewerMode(entry: ScreenshotManifestEntry): ViewerMode {
    const mode = this.viewerMode();
    if (this.isModeAvailable(entry, mode)) return mode;
    return this.defaultMode(entry);
  }

  isModeAvailable(entry: ScreenshotManifestEntry, mode: ViewerMode): boolean {
    const images = entry.images;
    switch (mode) {
      case 'side-by-side':
      case 'overlay':
        return Boolean(images.previous && images.current);
      case 'blink':
        return Boolean(images.previous && images.current) && !this.reducedMotion();
      case 'diff':
        return Boolean(images.diff);
      case 'current':
        return Boolean(images.current);
      case 'baseline':
        return Boolean(images.previous);
    }
  }

  modeUnavailableReason(entry: ScreenshotManifestEntry, mode: ViewerMode): string | null {
    if (this.isModeAvailable(entry, mode)) return null;
    if (mode === 'blink' && entry.images.previous && entry.images.current && this.reducedMotion()) {
      return 'Blink is disabled because reduced motion is preferred.';
    }
    if (mode === 'diff') return 'Pixel-diff image is unavailable for this entry.';
    if (mode === 'current') return 'Current image is unavailable for this entry.';
    if (mode === 'baseline') return 'Baseline image is unavailable for this entry.';
    return 'Both baseline and current images are required for this comparison mode.';
  }

  disabledModeReasons(entry: ScreenshotManifestEntry): string[] {
    return VIEWER_MODES.filter((mode) => !this.isModeAvailable(entry, mode))
      .map((mode) => this.modeUnavailableReason(entry, mode))
      .filter((reason): reason is string => Boolean(reason));
  }

  modeLabel(mode: ViewerMode): string {
    switch (mode) {
      case 'side-by-side':
        return 'Side by side';
      case 'overlay':
        return 'Overlay slider';
      case 'diff':
        return 'Pixel diff';
      case 'blink':
        return 'Blink';
      case 'current':
        return 'Current only';
      case 'baseline':
        return 'Baseline only';
    }
  }

  dimensionMismatch(entry: ScreenshotManifestEntry): string | null {
    const previous = this.imageDimensions()[this.imageKey(entry, 'previous')];
    const current = this.imageDimensions()[this.imageKey(entry, 'current')];
    if (!previous || !current) return null;
    if (previous.width === current.width && previous.height === current.height) return null;
    return `Previous ${previous.width}×${previous.height}px · Current ${current.width}×${current.height}px`;
  }

  onViewerKeydown(event: KeyboardEvent): void {
    if (!this.viewerEntry()) return;
    const target = event.target;
    const isFormControl =
      target instanceof HTMLElement &&
      (target.tagName === 'INPUT' || target.tagName === 'SELECT' || target.tagName === 'TEXTAREA');
    if (!isFormControl && (event.key === 'ArrowLeft' || event.key === 'ArrowRight')) {
      event.preventDefault();
      this.stepViewer(event.key === 'ArrowRight' ? 1 : -1);
      return;
    }
    if (event.key === 'Tab') {
      this.trapFocus(event);
    }
  }

  downloadName(entry: ScreenshotManifestEntry, kind: ImageKind): string {
    return `${entry.app}-${entry.device}-${entry.state}-${kind}.png`;
  }

  imageCaption(entry: ScreenshotManifestEntry, kind: string): string {
    return `${entry.platform} / ${entry.app} / ${entry.device} / ${entry.state} — ${kind}`;
  }

  formatInteger(value: number): string {
    return new Intl.NumberFormat('en-US').format(value);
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
    this.stopBlink();
    this.viewerEntry.set(entry);
    this.failedImages.set(new Set());
    this.imageDimensions.set({});
    this.overlayPosition.set(50);
    this.zoom.set(1);
    this.pan.set({ x: 0, y: 0 });
    this.actualSize.set(false);
    const mode =
      preferredMode && this.isModeAvailable(entry, preferredMode)
        ? preferredMode
        : this.defaultMode(entry);
    this.viewerMode.set(mode);
    queueMicrotask(() => this.viewerDialog()?.nativeElement.focus());
    if (syncUrl) {
      this.syncUrl('push');
    }
  }

  private resetViewerState(): void {
    this.stopBlink();
    this.viewerEntry.set(null);
    this.failedImages.set(new Set());
    this.imageDimensions.set({});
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
      if (!this.viewerEntries().some((entry) => this.sameEntry(entry, selected))) {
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

  private initializeTheme(): void {
    this.themePreference.set(readStoredReportTheme());
    this.applyCurrentTheme();
    this.stopThemeWatch?.();
    this.stopThemeWatch = watchSystemReportTheme((systemTheme) => {
      if (this.themePreference() === 'system') {
        this.applyResolvedTheme(resolveReportTheme('system', systemTheme));
      }
    });
  }

  private applyCurrentTheme(): void {
    this.applyResolvedTheme(resolveReportTheme(this.themePreference(), getSystemReportTheme()));
  }

  private applyResolvedTheme(theme: ResolvedReportTheme): void {
    this.resolvedReportTheme.set(theme);
    applyReportTheme(theme);
  }

  private defaultMode(entry: ScreenshotManifestEntry): ViewerMode {
    if (entry.status === 'changed') {
      if (entry.images.previous && entry.images.current) return 'side-by-side';
      if (entry.images.diff) return 'diff';
    }
    if (entry.images.current) return 'current';
    if (entry.images.previous) return 'baseline';
    return 'diff';
  }

  private trapFocus(event: KeyboardEvent): void {
    const dialog = this.viewerDialog()?.nativeElement;
    if (!dialog) return;
    const focusables = Array.from(
      dialog.querySelectorAll<HTMLElement>(
        'button:not([disabled]), a[href], input:not([disabled]), select:not([disabled]), [tabindex]:not([tabindex="-1"])',
      ),
    );
    if (focusables.length === 0) {
      event.preventDefault();
      dialog.focus();
      return;
    }
    const first = focusables[0];
    const last = focusables.at(-1) ?? first;
    const active = document.activeElement;
    if (event.shiftKey && (active === first || active === dialog)) {
      event.preventDefault();
      last.focus();
    } else if (!event.shiftKey && active === last) {
      event.preventDefault();
      first.focus();
    }
  }

  private imageKey(entry: ScreenshotManifestEntry, kind: ImageKind): string {
    return `${entry.platform}/${entry.app}/${entry.device}/${entry.state}/${kind}`;
  }

  private markImageFailure(key: string): void {
    this.failedImages.update((failed) => {
      const next = new Set(failed);
      next.add(key);
      return next;
    });
  }

  private clearImageFailure(key: string): void {
    if (!this.failedImages().has(key)) return;
    this.failedImages.update((failed) => {
      const next = new Set(failed);
      next.delete(key);
      return next;
    });
  }

  private sameEntry(left: ScreenshotManifestEntry, right: ScreenshotManifestEntry): boolean {
    return (
      left.platform === right.platform &&
      left.app === right.app &&
      left.device === right.device &&
      left.state === right.state
    );
  }

  private async load(): Promise<void> {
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
}
