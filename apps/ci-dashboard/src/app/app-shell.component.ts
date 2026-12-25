import { ChangeDetectionStrategy, Component, input, output } from '@angular/core';
import type { ReportThemePreference } from './report-theme';
import { ReportThemeSelectorComponent } from './report-theme-selector.component';

export const DASHBOARD_SECTIONS = [
  { id: 'overview', label: 'Overview' },
  { id: 'affected', label: 'Affected projects' },
  { id: 'nx', label: 'Nx execution' },
  { id: 'quality', label: 'Tests & quality' },
  { id: 'screenshots', label: 'Screenshots' },
] as const;

export type DashboardSection = (typeof DASHBOARD_SECTIONS)[number]['id'];

@Component({
  selector: 'mw-app-shell',
  standalone: true,
  imports: [ReportThemeSelectorComponent],
  templateUrl: './app-shell.component.html',
  styleUrl: './app-shell.component.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class AppShellComponent {
  readonly activeSection = input.required<DashboardSection>();
  readonly dashboardAvailable = input(false);
  readonly screenshotsAvailable = input(false);
  readonly showThemeControl = input(true);
  readonly themePreference = input.required<ReportThemePreference>();

  readonly sectionChange = output<DashboardSection>();
  readonly themePreferenceChange = output<ReportThemePreference>();

  readonly sections = DASHBOARD_SECTIONS;

  sectionAvailable(section: DashboardSection): boolean {
    return section === 'screenshots' ? this.screenshotsAvailable() : this.dashboardAvailable();
  }

  selectSection(section: DashboardSection): void {
    this.sectionChange.emit(section);
  }
}
