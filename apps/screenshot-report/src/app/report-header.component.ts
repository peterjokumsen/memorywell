import { ChangeDetectionStrategy, Component, input, output } from '@angular/core';
import type { ScreenshotManifestSummary, ScreenshotStatus } from './manifest';
import { formatInteger } from './report-display';
import type { ReportThemePreference } from './report-theme';
import { ReportThemeSelectorComponent } from './report-theme-selector.component';

@Component({
  selector: 'mw-report-header',
  standalone: true,
  imports: [ReportThemeSelectorComponent],
  templateUrl: './report-header.component.html',
  styleUrl: './report-header.component.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class ReportHeaderComponent {
  readonly baselineLabel = input<string | null>(null);
  readonly summary = input<ScreenshotManifestSummary | null>(null);
  readonly themePreference = input.required<ReportThemePreference>();
  readonly selectedStatuses = input.required<readonly ScreenshotStatus[]>();

  readonly themePreferenceChange = output<ReportThemePreference>();
  readonly statusToggle = output<ScreenshotStatus>();
  readonly totalSelect = output<void>();

  readonly format = formatInteger;

  isStatusSelected(status: ScreenshotStatus): boolean {
    return this.selectedStatuses().includes(status);
  }

  isTotalSelected(): boolean {
    return this.selectedStatuses().length === 0;
  }
}
