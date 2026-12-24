import { ChangeDetectionStrategy, Component, OnDestroy, OnInit, inject } from '@angular/core';
import { ComparisonViewerComponent } from './comparison-viewer.component';
import { ReportFilterToolbarComponent } from './report-filter-toolbar.component';
import type { FilterField } from './report-filters';
import { ReportGalleryComponent } from './report-gallery.component';
import { ReportHeaderComponent } from './report-header.component';
import { ReportMatrixComponent } from './report-matrix.component';
import { ReportOverviewComponent } from './report-overview.component';
import { ReportStateService } from './report-state.service';
import type { ReportThemePreference } from './report-theme';
import { ReportThemeService } from './report-theme.service';
import type { ViewerMode } from './report-url';

@Component({
  selector: 'mw-screenshot-report-root',
  standalone: true,
  imports: [
    ComparisonViewerComponent,
    ReportFilterToolbarComponent,
    ReportGalleryComponent,
    ReportHeaderComponent,
    ReportMatrixComponent,
    ReportOverviewComponent,
  ],
  providers: [ReportStateService, ReportThemeService],
  templateUrl: './app.component.html',
  styleUrl: './app.component.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class AppComponent implements OnInit, OnDestroy {
  readonly state = inject(ReportStateService);
  readonly theme = inject(ReportThemeService);

  readonly manifest = this.state.manifest;
  readonly summary = this.state.summary;
  readonly loading = this.state.loading;
  readonly error = this.state.error;
  readonly filters = this.state.filters;
  readonly sortKey = this.state.sortKey;
  readonly reportView = this.state.reportView;
  readonly viewerEntry = this.state.viewerEntry;
  readonly viewerMode = this.state.viewerMode;
  readonly copyStatus = this.state.copyStatus;
  readonly copyFallbackUrl = this.state.copyFallbackUrl;
  readonly reducedMotion = this.state.reducedMotion;
  readonly themePreference = this.theme.preference;
  readonly resolvedReportTheme = this.theme.resolvedTheme;

  ngOnInit(): void {
    void this.state.load();
  }

  ngOnDestroy(): void {
    this.state.destroy();
  }

  setThemePreference(preference: ReportThemePreference): void {
    this.theme.setPreference(preference);
  }

  updateFilter(field: FilterField, value: string): void {
    this.state.updateFilter(field, value);
  }

  updateSort(value: string): void {
    this.state.updateSort(value);
  }

  updateView(value: string): void {
    this.state.updateView(value);
  }

  resetFilters(): void {
    this.state.resetFilters();
  }

  setViewerMode(mode: ViewerMode): void {
    this.state.setViewerMode(mode);
  }

  copyFilteredViewLink(): Promise<void> {
    return this.state.copyFilteredViewLink();
  }

  copyScreenshotLink(): Promise<void> {
    return this.state.copyScreenshotLink();
  }
}
