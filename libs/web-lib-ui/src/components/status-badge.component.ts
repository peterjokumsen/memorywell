import { ChangeDetectionStrategy, Component, input } from '@angular/core';

export type StatusBadgeTone = 'neutral' | 'info' | 'success' | 'warning' | 'error';

@Component({
  selector: 'mw-status-badge',
  standalone: true,
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `<span [class]="'mw-status-badge mw-badge--' + tone()">{{ label() }}</span>`,
  styles: [
    `
      .mw-status-badge {
        display: inline-flex;
        align-items: center;
        gap: var(--mw-space-1);
        padding: 0.125rem var(--mw-space-2);
        border-radius: var(--mw-radius-pill);
        font-family: var(--mw-font-body);
        font-size: var(--mw-font-size-xs);
        font-weight: var(--mw-font-weight-semibold);
        line-height: var(--mw-line-height-normal);
        white-space: nowrap;
      }
      .mw-badge--neutral {
        background: var(--mw-surface-variant);
        color: var(--mw-text);
      }
      .mw-badge--info {
        background: var(--mw-info-bg);
        color: var(--mw-info);
      }
      .mw-badge--success {
        background: var(--mw-success-bg);
        color: var(--mw-success);
      }
      .mw-badge--warning {
        background: var(--mw-warning-bg);
        color: var(--mw-warning);
      }
      .mw-badge--error {
        background: var(--mw-error-bg);
        color: var(--mw-error);
      }
    `,
  ],
})
export class StatusBadgeComponent {
  readonly label = input.required<string>();
  readonly tone = input<StatusBadgeTone>('neutral');
}
