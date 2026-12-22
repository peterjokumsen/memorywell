import { ChangeDetectionStrategy, Component, input, output } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { MatCardModule } from '@angular/material/card';

@Component({
  selector: 'mw-error-state',
  standalone: true,
  imports: [MatButtonModule, MatCardModule],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <mat-card appearance="outlined" class="mw-error-state" role="alert">
      <mat-card-content class="mw-error-content">
        <h2 class="mw-error-title">{{ title() }}</h2>
        @if (description()) {
          <p class="mw-error-description">{{ description() }}</p>
        }
        <ng-content />
        @if (retryable()) {
          <button mat-flat-button color="primary" type="button" (click)="retry.emit()">
            {{ retryLabel() }}
          </button>
        }
      </mat-card-content>
    </mat-card>
  `,
  styles: [
    `
      .mw-error-state {
        border: 1px solid color-mix(in srgb, var(--mw-error) 30%, transparent);
        border-radius: var(--mw-radius-card);
        background: var(--mw-error-bg);
        color: var(--mw-error);
        overflow-wrap: anywhere;
      }
      .mw-error-content {
        display: flex;
        flex-direction: column;
        align-items: flex-start;
        gap: var(--mw-space-3);
        padding: var(--mw-space-6) var(--mw-space-4);
      }
      .mw-error-title {
        margin: 0;
        color: var(--mw-error);
        font-family: var(--mw-font-display);
        font-size: var(--mw-font-size-xl);
      }
      .mw-error-description {
        margin: 0;
        color: var(--mw-text);
      }
    `,
  ],
})
export class ErrorStateComponent {
  readonly title = input<string>('Something went wrong');
  readonly description = input<string>('');
  readonly retryable = input(false);
  readonly retryLabel = input<string>('Try again');
  readonly retry = output<void>();
}
