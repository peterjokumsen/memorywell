import { ChangeDetectionStrategy, Component, input } from '@angular/core';
import { MatCardModule } from '@angular/material/card';

@Component({
  selector: 'mw-empty-state',
  standalone: true,
  imports: [MatCardModule],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <mat-card appearance="outlined" class="mw-empty-card">
      <mat-card-content>
        <h2 class="mw-empty-title">{{ title() }}</h2>
        <p class="mw-empty-description">{{ description() }}</p>
        <ng-content />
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
      .mw-empty-description {
        margin: 0 0 var(--mw-space-4);
        color: var(--mw-text-muted);
      }
    `,
  ],
})
export class EmptyStateComponent {
  readonly title = input.required<string>();
  readonly description = input<string>('');
}
