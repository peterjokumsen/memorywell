import { ChangeDetectionStrategy, Component, input } from '@angular/core';
import { MatCardModule } from '@angular/material/card';

@Component({
  selector: 'mw-loading-state',
  standalone: true,
  imports: [MatCardModule],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <mat-card appearance="outlined" class="mw-state-card" role="status" aria-live="polite">
      <mat-card-content class="mw-state-content">
        <span class="mw-state-spinner" aria-hidden="true"></span>
        <p class="mw-state-title">{{ title() }}</p>
        @if (description()) {
          <p class="mw-state-description">{{ description() }}</p>
        }
      </mat-card-content>
    </mat-card>
  `,
  styles: [
    `
      .mw-state-card {
        border-radius: var(--mw-radius-card);
        background: var(--mw-surface);
        box-shadow: var(--mw-elevation-1);
        overflow-wrap: anywhere;
      }
      .mw-state-content {
        display: flex;
        flex-direction: column;
        align-items: center;
        gap: var(--mw-space-3);
        padding: var(--mw-space-6) var(--mw-space-4);
        text-align: center;
      }
      .mw-state-spinner {
        width: 1.75rem;
        height: 1.75rem;
        border: 3px solid var(--mw-border);
        border-top-color: var(--mw-primary);
        border-radius: var(--mw-radius-pill);
        animation: mw-state-spin 900ms linear infinite;
      }
      .mw-state-title {
        margin: 0;
        color: var(--mw-text);
        font-family: var(--mw-font-display);
        font-size: var(--mw-font-size-lg);
        font-weight: var(--mw-font-weight-semibold);
      }
      .mw-state-description {
        margin: 0;
        color: var(--mw-text-muted);
      }
      @keyframes mw-state-spin {
        to {
          transform: rotate(360deg);
        }
      }
      @media (prefers-reduced-motion: reduce) {
        .mw-state-spinner {
          animation: none;
        }
      }
    `,
  ],
})
export class LoadingStateComponent {
  readonly title = input<string>('Loading…');
  readonly description = input<string>('');
}
