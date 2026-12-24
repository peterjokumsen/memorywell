import { Injectable, OnDestroy, signal } from '@angular/core';
import {
  createReportThemeController,
  type ReportThemeController,
  type ReportThemePreference,
  type ResolvedReportTheme,
} from './report-theme';

@Injectable()
export class ReportThemeService implements OnDestroy {
  private readonly controller: ReportThemeController;
  private readonly unsubscribe: () => void;

  readonly preference = signal<ReportThemePreference>('system');
  readonly resolvedTheme = signal<ResolvedReportTheme>('light');

  constructor() {
    this.controller = createReportThemeController();
    this.preference.set(this.controller.getPreference());
    this.resolvedTheme.set(this.controller.getResolvedTheme());
    this.unsubscribe = this.controller.subscribe((theme, preference) => {
      this.resolvedTheme.set(theme);
      this.preference.set(preference);
    });
  }

  setPreference(preference: ReportThemePreference): void {
    this.controller.setPreference(preference);
  }

  ngOnDestroy(): void {
    this.unsubscribe();
    this.controller.dispose();
  }
}
