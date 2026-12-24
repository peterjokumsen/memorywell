import { ChangeDetectionStrategy, Component, input, output } from '@angular/core';
import { REPORT_THEME_PREFERENCES, type ReportThemePreference } from './report-theme';

@Component({
  selector: 'mw-report-theme-selector',
  standalone: true,
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <fieldset class="report-theme" aria-labelledby="report-theme-label">
      <legend id="report-theme-label" class="report-theme-label">Report theme</legend>
      <div class="report-theme-options">
        @for (option of preferences; track option) {
          <button
            type="button"
            class="reset-button theme-option"
            [class.is-active]="preference() === option"
            [attr.aria-pressed]="preference() === option"
            [attr.data-testid]="'report-theme-' + option"
            (click)="select(option)"
          >
            {{ label(option) }}
          </button>
        }
      </div>
    </fieldset>
  `,
  styles: `
    :host {
      display: block;
      min-width: 0;
    }

    .report-theme {
      display: flex;
      flex-direction: column;
      gap: var(--report-space-1);
      min-width: 0;
      margin: 0;
      padding: var(--report-space-2);
      border: var(--report-border-width) solid var(--report-border);
      border-radius: var(--report-radius-md);
      background: var(--report-surface);
      box-shadow: var(--report-shadow-sm);
    }

    .report-theme-label {
      padding: 0;
      color: var(--report-text-muted);
      font-size: var(--report-font-size-xs);
      font-weight: 700;
      letter-spacing: 0.04em;
      text-transform: uppercase;
    }

    .report-theme-options {
      display: flex;
      flex-wrap: wrap;
      gap: var(--report-space-1);
    }

    .theme-option.is-active,
    .theme-option[aria-pressed='true'] {
      border-color: var(--report-primary);
      background: var(--report-primary);
      color: var(--report-primary-contrast);
    }

    @media (max-width: 760px) {
      :host,
      .report-theme {
        width: 100%;
      }
    }
  `,
})
export class ReportThemeSelectorComponent {
  readonly preference = input.required<ReportThemePreference>();
  readonly preferenceChange = output<ReportThemePreference>();
  readonly preferences = REPORT_THEME_PREFERENCES;

  label(preference: ReportThemePreference): string {
    switch (preference) {
      case 'system':
        return 'System';
      case 'light':
        return 'Light';
      case 'dark':
        return 'Dark';
    }
  }

  select(preference: ReportThemePreference): void {
    if (!(REPORT_THEME_PREFERENCES as readonly string[]).includes(preference)) return;
    this.preferenceChange.emit(preference);
  }
}
