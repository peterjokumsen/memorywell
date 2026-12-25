import {
  ChangeDetectionStrategy,
  Component,
  OnDestroy,
  OnInit,
  computed,
  inject,
  signal,
} from '@angular/core';
import { AppShellComponent, type DashboardSection } from './app-shell.component';
import { ComparisonViewerComponent } from './comparison-viewer.component';
import { DashboardAffectedComponent } from './dashboard/dashboard-affected.component';
import { DashboardDataService } from './dashboard/dashboard-data.service';
import { DashboardNxComponent } from './dashboard/dashboard-nx.component';
import { DashboardOverviewComponent } from './dashboard/dashboard-overview.component';
import { DashboardQualityComponent } from './dashboard/dashboard-quality.component';
import type { DashboardReport } from './dashboard/dashboard-report';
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

type DashboardLoadState = 'loading' | 'loaded' | 'missing' | 'error';

@Component({
  selector: 'mw-ci-dashboard-root',
  standalone: true,
  imports: [
    AppShellComponent,
    ComparisonViewerComponent,
    DashboardAffectedComponent,
    DashboardNxComponent,
    DashboardOverviewComponent,
    DashboardQualityComponent,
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
  private readonly dashboardData = inject(DashboardDataService);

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

  readonly selectedSection = signal<DashboardSection | null>(null);
  readonly dashboardReport = signal<DashboardReport | null>(null);
  readonly dashboardState = signal<DashboardLoadState>('loading');
  readonly dashboardError = signal<string | null>(null);
  readonly activeSection = computed<DashboardSection>(() => {
    const selected = this.selectedSection();
    if (selected) return selected;
    if (this.dashboardState() === 'loaded') return 'overview';
    if (this.dashboardState() === 'loading') return 'screenshots';
    if (this.manifest() || this.state.error() || this.loading()) return 'screenshots';
    return 'overview';
  });

  ngOnInit(): void {
    void this.loadReports();
  }

  ngOnDestroy(): void {
    this.state.destroy();
  }

  private async loadReports(): Promise<void> {
    const dashboardLoad = this.dashboardData.load().then((result) => {
      if (result.status === 'loaded') {
        this.dashboardReport.set(result.report);
        this.dashboardState.set('loaded');
        this.dashboardError.set(null);
      } else if (result.status === 'missing') {
        this.dashboardReport.set(null);
        this.dashboardState.set('missing');
        this.dashboardError.set(null);
      } else {
        this.dashboardReport.set(null);
        this.dashboardState.set('error');
        this.dashboardError.set(result.error);
      }
    });
    await Promise.all([dashboardLoad, this.state.loadOptional()]);
  }

  selectSection(section: DashboardSection): void {
    this.selectedSection.set(section);
  }

  showShellThemeControl(): boolean {
    return this.activeSection() !== 'screenshots';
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
