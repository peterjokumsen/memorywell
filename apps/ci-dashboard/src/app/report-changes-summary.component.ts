import { ChangeDetectionStrategy, Component, input, output } from '@angular/core';
import { formatInteger } from './report-display';

@Component({
  selector: 'mw-report-changes-summary',
  standalone: true,
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <section class="changes-summary" aria-label="Changes view summary">
      <p>
        <strong>{{ format(changeCount()) }}</strong> changed/new/removed screenshot{{
          changeCount() === 1 ? '' : 's'
        }}
        match the current filters.
      </p>
      @if (unchangedCount() > 0) {
        <button
          type="button"
          class="reset-button unchanged-toggle"
          data-testid="unchanged-toggle"
          [attr.aria-expanded]="showUnchanged()"
          aria-controls="changes-unchanged"
          (click)="toggleUnchanged.emit()"
        >
          {{ showUnchanged() ? 'Hide' : 'Show' }}
          {{ format(unchangedCount()) }} unchanged screenshot{{ unchangedCount() === 1 ? '' : 's' }}
        </button>
      }
    </section>
  `,
  styles: `
    :host {
      display: block;
    }

    .changes-summary {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      justify-content: space-between;
      gap: var(--report-space-3);
      margin-bottom: var(--report-space-3);
      padding: var(--report-space-3);
      border: var(--report-border-width) solid var(--report-border);
      border-radius: var(--report-radius-md);
      background: var(--report-surface);
      scroll-margin-top: 14rem;
    }

    .changes-summary p {
      margin: 0;
      font-size: var(--report-font-size-sm);
    }
  `,
})
export class ReportChangesSummaryComponent {
  readonly changeCount = input.required<number>();
  readonly unchangedCount = input.required<number>();
  readonly showUnchanged = input.required<boolean>();
  readonly toggleUnchanged = output<void>();
  readonly format = formatInteger;
}
