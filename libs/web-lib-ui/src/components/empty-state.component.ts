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
        padding: 2rem 1rem;
        border-radius: var(--mw-radius-card);
      }
      .mw-empty-title {
        margin: 0 0 0.5rem;
        font-size: 1.25rem;
      }
      .mw-empty-description {
        margin: 0 0 1rem;
        color: var(--mw-text-muted);
      }
    `,
  ],
})
export class EmptyStateComponent {
  readonly title = input.required<string>();
  readonly description = input<string>('');
}
