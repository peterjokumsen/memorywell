import { ChangeDetectionStrategy, Component, input } from '@angular/core';
import { MatCardModule } from '@angular/material/card';

@Component({
  selector: 'mw-empty-state',
  standalone: true,
  imports: [MatCardModule],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <mat-card
      appearance="outlined"
      class="mw-empty-card"
      [class.mw-empty-card--compact]="compact()"
      role="status"
      aria-live="polite"
    >
      <mat-card-content>
        <h2 class="mw-empty-title">{{ title() }}</h2>
        <p class="mw-empty-description">{{ description() }}</p>
        <div class="mw-empty-actions">
          <ng-content />
        </div>
      </mat-card-content>
    </mat-card>
  `,
  styles: [
    `
      .mw-empty-card {
        text-align: center;
        padding: var(--mw-space-8) var(--mw-space-4);
        border-radius: var(--mw-radius-card);
        background: var(--mw-surface);
        box-shadow: var(--mw-elevation-1);
        overflow-wrap: anywhere;
      }
      .mw-empty-title {
        margin: 0 0 var(--mw-space-2);
        font-family: var(--mw-font-display);
        font-size: var(--mw-font-size-xl);
        color: var(--mw-text);
      }
      .mw-empty-card--compact {
        padding: var(--mw-space-3);
        box-shadow: none;
      }
      .mw-empty-card--compact .mw-empty-title {
        font-size: var(--mw-font-size-md);
      }
      .mw-empty-description {
        margin: 0;
        color: var(--mw-text-muted);
      }
      .mw-empty-actions {
        display: flex;
        flex-wrap: wrap;
        justify-content: center;
        gap: var(--mw-space-2);
        margin-top: var(--mw-space-4);
      }
      .mw-empty-actions:empty {
        display: none;
      }
    `,
  ],
})
export class EmptyStateComponent {
  readonly title = input.required<string>();
  readonly description = input<string>('');
  readonly compact = input(false);
}
