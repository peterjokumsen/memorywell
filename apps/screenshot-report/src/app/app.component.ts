import {
  ChangeDetectionStrategy,
  Component,
  HostListener,
  OnInit,
  computed,
  inject,
  signal,
} from '@angular/core';
import {
  summarizeEntries,
  type ScreenshotManifest,
  type ScreenshotManifestEntry,
} from './manifest';
import { ReportDataService } from './report-data.service';
import {
  ALL_FILTER,
  defaultFilters,
  filterEntries,
  filterOptions,
  groupEntries,
  hasActiveFilters,
  type FilterField,
  type ReportFilters,
  type StatusFilter,
} from './report-filters';

interface SelectedImage {
  src: string;
  caption: string;
  alt: string;
}

@Component({
  selector: 'mw-screenshot-report-root',
  standalone: true,
  templateUrl: './app.component.html',
  styleUrl: './app.component.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class AppComponent implements OnInit {
  private readonly reportData = inject(ReportDataService);

  readonly allFilter = ALL_FILTER;
  readonly manifest = signal<ScreenshotManifest | null>(null);
  readonly loading = signal(true);
  readonly error = signal<string | null>(null);
  readonly filters = signal<ReportFilters>(defaultFilters());
  readonly selectedImage = signal<SelectedImage | null>(null);

  readonly entries = computed(() => this.manifest()?.entries ?? []);
  readonly summary = computed(() => summarizeEntries(this.entries()));
  readonly options = computed(() => filterOptions(this.entries()));
  readonly filteredEntries = computed(() => filterEntries(this.entries(), this.filters()));
  readonly groups = computed(() => groupEntries(this.filteredEntries()));
  readonly hasActiveFilters = computed(() => hasActiveFilters(this.filters()));

  ngOnInit(): void {
    void this.load();
  }

  @HostListener('document:keydown.escape')
  closeImage(): void {
    this.selectedImage.set(null);
  }

  updateFilter(field: FilterField, value: string): void {
    this.filters.update((current) => {
      switch (field) {
        case 'platform':
          return { ...current, platform: value };
        case 'app':
          return { ...current, app: value };
        case 'device':
          return { ...current, device: value };
        case 'state':
          return { ...current, state: value };
        case 'status':
          return { ...current, status: value as StatusFilter };
      }
    });
  }

  resetFilters(): void {
    this.filters.set(defaultFilters());
  }

  openImage(src: string | undefined, caption: string, alt: string): void {
    if (!src) {
      return;
    }
    this.selectedImage.set({ src, caption, alt });
  }

  imageCaption(entry: ScreenshotManifestEntry, kind: string): string {
    return `${entry.platform} / ${entry.app} / ${entry.device} / ${entry.state} — ${kind}`;
  }

  formatInteger(value: number): string {
    return new Intl.NumberFormat('en-US').format(value);
  }

  diffPercent(entry: ScreenshotManifestEntry): string {
    const total = entry.comparisonPixels ?? 0;
    const diff = entry.diffPixels ?? 0;
    if (total <= 0) {
      return '0.00%';
    }
    return `${((diff / total) * 100).toFixed(2)}%`;
  }

  private async load(): Promise<void> {
    this.loading.set(true);
    this.error.set(null);
    try {
      const manifest = await this.reportData.load();
      this.manifest.set(manifest);
    } catch (error) {
      this.error.set(
        error instanceof Error ? error.message : 'Could not load screenshot manifest.',
      );
    } finally {
      this.loading.set(false);
    }
  }
}
