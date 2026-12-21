import { ChangeDetectionStrategy, Component, input } from '@angular/core';

export type BannerTone = 'info' | 'success' | 'error';

export interface FeedbackState {
  message: string | null;
  tone: BannerTone;
}

@Component({
  selector: 'mw-status-banner',
  standalone: true,
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div
      [class]="'mw-banner mw-banner--' + tone()"
      [attr.role]="tone() === 'error' ? 'alert' : 'status'"
      [hidden]="!message()"
    >
      {{ message() }}
    </div>
  `,
  styles: [
    `
      .mw-banner {
        padding: var(--mw-space-3) var(--mw-space-4);
        border: 1px solid transparent;
        border-radius: var(--mw-radius-md);
        margin-bottom: var(--mw-space-4);
        font-weight: var(--mw-font-weight-medium);
        overflow-wrap: anywhere;
      }
      .mw-banner[hidden] {
        display: none;
      }
      .mw-banner--info {
        background: var(--mw-info-bg);
        border-color: color-mix(in srgb, var(--mw-info) 25%, transparent);
        color: var(--mw-info);
      }
      .mw-banner--success {
        background: var(--mw-success-bg);
        border-color: color-mix(in srgb, var(--mw-success) 25%, transparent);
        color: var(--mw-success);
      }
      .mw-banner--error {
        background: var(--mw-error-bg);
        border-color: color-mix(in srgb, var(--mw-error) 25%, transparent);
        color: var(--mw-error);
      }
    `,
  ],
})
export class StatusBannerComponent {
  readonly message = input<string | null>(null);
  readonly tone = input<BannerTone>('info');
}
