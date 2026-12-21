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
    @if (message()) {
      <div class="mw-banner" [class]="'mw-banner mw-banner--' + tone()" role="status">
        {{ message() }}
      </div>
    }
  `,
  styles: [
    `
      .mw-banner {
        padding: 0.75rem 1rem;
        border-radius: 12px;
        margin-bottom: 1rem;
        font-weight: 500;
        overflow-wrap: anywhere;
      }
      .mw-banner--info {
        background: var(--mw-surface-variant);
        color: var(--mw-text);
      }
      .mw-banner--success {
        background: rgba(56, 142, 60, 0.14);
        color: var(--mw-success, #2e7d32);
      }
      .mw-banner--error {
        background: rgba(201, 74, 74, 0.14);
        color: var(--mw-error, #c94a4a);
      }
    `,
  ],
})
export class StatusBannerComponent {
  readonly message = input<string | null>(null);
  readonly tone = input<BannerTone>('info');
}
