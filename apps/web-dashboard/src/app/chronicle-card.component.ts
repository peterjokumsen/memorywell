import { ChangeDetectionStrategy, Component, input, output } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { MatCardModule } from '@angular/material/card';
import { RouterLink } from '@angular/router';
import type { ChildChronicle } from '@memorywell/ts-lib-domain';

@Component({
  selector: 'mw-chronicle-card',
  standalone: true,
  imports: [RouterLink, MatButtonModule, MatCardModule],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <mat-card appearance="outlined" class="chronicle-card">
      <mat-card-header>
        <mat-card-title>{{ chronicle().name }}</mat-card-title>
        <mat-card-subtitle
          >{{ chronicle().age }} · {{ chronicle().memoryCount }} memories</mat-card-subtitle
        >
      </mat-card-header>
      <mat-card-content>
        <p class="activity">Last activity: {{ chronicle().lastActivity }}</p>
      </mat-card-content>
      <mat-card-actions>
        <a
          mat-flat-button
          color="primary"
          routerLink="/timeline"
          (click)="selectChronicle.emit(chronicle().id)"
        >
          View Timeline
        </a>
        <a mat-stroked-button routerLink="/chat" (click)="selectChronicle.emit(chronicle().id)">
          Ask Prompter
        </a>
      </mat-card-actions>
    </mat-card>
  `,
  styles: [
    `
      .chronicle-card {
        border-radius: var(--mw-radius-card);
      }
      .activity {
        color: var(--mw-text-muted);
        margin: 0.5rem 0;
      }
      mat-card-actions {
        display: flex;
        flex-wrap: wrap;
        gap: 0.5rem;
        padding: 0.75rem 1rem;
      }
    `,
  ],
})
export class ChronicleCardComponent {
  readonly chronicle = input.required<ChildChronicle>();
  readonly selectChronicle = output<string>();
}
