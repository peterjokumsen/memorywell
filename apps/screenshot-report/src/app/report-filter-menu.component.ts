import { ChangeDetectionStrategy, Component, input, output } from '@angular/core';

export interface ReportFilterMenuOption {
  value: string;
  label: string;
  icon?: string;
  count?: string;
}

@Component({
  selector: 'mw-report-filter-menu',
  standalone: true,
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <details class="filter-menu" [attr.data-testid]="testId()">
      <summary class="filter-menu-summary">
        <span>{{ label() }}</span>
        <span class="filter-selection">{{ selectionLabel() }}</span>
      </summary>
      <fieldset class="filter-options" [class.filter-options--wide]="wide()">
        <legend>{{ legend() }}</legend>
        @if (options().length === 0 && emptyMessage()) {
          <p class="filter-options-empty">{{ emptyMessage() }}</p>
        }
        @for (option of options(); track option.value) {
          <label class="filter-option">
            <input
              type="checkbox"
              [attr.value]="option.value"
              [checked]="selected().includes(option.value)"
              (change)="optionToggle.emit(option.value)"
            />
            @if (option.icon) {
              <span class="status-icon" aria-hidden="true">{{ option.icon }}</span>
            }
            <span>{{ option.label }}</span>
            @if (option.count !== undefined) {
              <span class="filter-option-count">{{ option.count }}</span>
            }
          </label>
        }
      </fieldset>
    </details>
  `,
  styles: `
    :host {
      display: block;
    }

    .filter-menu {
      position: relative;
    }

    .filter-menu-summary {
      display: inline-flex;
      align-items: center;
      gap: 0.45rem;
      padding: 0.4rem 0.7rem;
      border: var(--report-border-width) solid var(--report-border-strong);
      border-radius: var(--report-radius-sm);
      background: var(--report-surface-variant);
      color: var(--report-text);
      font-size: var(--report-font-size-sm);
      font-weight: 600;
      cursor: pointer;
      list-style: none;
    }

    .filter-menu-summary::-webkit-details-marker {
      display: none;
    }

    .filter-selection {
      color: var(--report-text-muted);
      font-size: var(--report-font-size-xs);
      font-variant-numeric: tabular-nums;
    }

    .filter-options {
      position: absolute;
      top: calc(100% + 0.35rem);
      left: 0;
      z-index: 40;
      display: flex;
      flex-direction: column;
      gap: 0.35rem;
      min-width: 14rem;
      max-width: min(22rem, 85vw);
      max-height: 18rem;
      margin: 0;
      padding: var(--report-space-3);
      overflow: auto;
      border: var(--report-border-width) solid var(--report-border-strong);
      border-radius: var(--report-radius-md);
      background: var(--report-surface);
      color: var(--report-text);
      box-shadow: 0 8px 24px rgb(0 0 0 / 18%);
    }

    .filter-options legend {
      padding: 0;
      margin-bottom: 0.25rem;
      color: var(--report-text-muted);
      font-size: var(--report-font-size-xs);
      font-weight: 700;
      text-transform: uppercase;
    }

    .filter-options--wide {
      min-width: min(20rem, 85vw);
    }

    .filter-option {
      display: flex;
      align-items: center;
      gap: 0.5rem;
      padding: 0.15rem 0;
      font-size: var(--report-font-size-sm);
      font-weight: 500;
      cursor: pointer;
    }

    .filter-option input {
      flex: none;
      width: 1rem;
      height: 1rem;
      accent-color: var(--report-primary);
    }

    .filter-option-count {
      margin-left: auto;
      color: var(--report-text-muted);
      font-size: var(--report-font-size-xs);
      font-variant-numeric: tabular-nums;
    }

    .filter-options-empty {
      margin: 0;
      color: var(--report-text-muted);
      font-size: var(--report-font-size-sm);
    }

    @media (max-width: 760px) {
      :host(:nth-last-child(-n + 2)) .filter-options {
        right: 0;
        left: auto;
      }

      .filter-options {
        max-width: calc(100vw - 2rem);
      }
    }
  `,
})
export class ReportFilterMenuComponent {
  readonly testId = input.required<string>();
  readonly label = input.required<string>();
  readonly legend = input.required<string>();
  readonly selectionLabel = input.required<string>();
  readonly options = input.required<readonly ReportFilterMenuOption[]>();
  readonly selected = input.required<readonly string[]>();
  readonly emptyMessage = input('');
  readonly wide = input(false);
  readonly optionToggle = output<string>();
}
