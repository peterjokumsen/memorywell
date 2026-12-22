import { ChangeDetectionStrategy, Component, computed, input, output } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { MatCardModule } from '@angular/material/card';
import { RouterLink } from '@angular/router';
import type { ChildChronicle } from '@memorywell/ts-lib-domain';
import { ContributorAvatarComponent } from './contributor-avatar.component';

@Component({
  selector: 'mw-chronicle-card',
  standalone: true,
  imports: [RouterLink, MatButtonModule, MatCardModule, ContributorAvatarComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <mat-card appearance="outlined" class="mw-chronicle-card">
      <div class="mw-chronicle-card__header">
        <mw-contributor-avatar [name]="chronicle().name" size="lg" />
        <div class="mw-chronicle-card__byline">
          <h3 class="mw-chronicle-card__title">{{ chronicle().name }}</h3>
          <p class="mw-chronicle-card__meta">
            <span class="mw-chronicle-card__chip">{{ chronicle().age }}</span>
            <span class="mw-chronicle-card__chip">{{ memoryCountLabel() }}</span>
          </p>
        </div>
      </div>
      <mat-card-content>
        <p class="mw-chronicle-card__activity">Last activity: {{ chronicle().lastActivity }}</p>
        <ng-content />
      </mat-card-content>
      <mat-card-actions>
        <a
          mat-stroked-button
          color="primary"
          routerLink="/timeline"
          (click)="selectChronicle.emit(chronicle().id)"
        >
          View Timeline
        </a>
        @if (canPrompt()) {
          <a mat-button routerLink="/chat" (click)="selectChronicle.emit(chronicle().id)">
            Ask Prompter
          </a>
        }
      </mat-card-actions>
    </mat-card>
  `,
  styles: [
    `
      .mw-chronicle-card {
        display: flex;
        flex-direction: column;
        height: 100%;
        border: 1px solid var(--mw-border);
        border-radius: var(--mw-radius-card);
        background: var(--mw-surface);
        box-shadow: var(--mw-elevation-1);
        overflow-wrap: anywhere;
      }
      .mw-chronicle-card__header {
        display: flex;
        align-items: center;
        gap: var(--mw-space-3);
        padding: var(--mw-space-4) var(--mw-space-4) 0;
        min-width: 0;
      }
      .mw-chronicle-card__byline {
        min-width: 0;
      }
      .mw-chronicle-card__title {
        margin: 0;
        font-size: var(--mw-font-size-xl);
        font-weight: var(--mw-font-weight-semibold);
      }
      .mw-chronicle-card__meta {
        display: flex;
        flex-wrap: wrap;
        gap: var(--mw-space-2);
        margin: var(--mw-space-2) 0 0;
        color: var(--mw-text-muted);
        font-size: var(--mw-font-size-sm);
      }
      .mw-chronicle-card__chip {
        display: inline-flex;
        align-items: center;
        min-height: 1.75rem;
        padding: 0 var(--mw-space-3);
        border-radius: var(--mw-radius-pill);
        background: var(--mw-surface-variant);
        color: var(--mw-text);
        font-weight: var(--mw-font-weight-medium);
      }
      .mw-chronicle-card mat-card-content {
        flex: 1 1 auto;
        padding: var(--mw-space-3) var(--mw-space-4) 0;
      }
      .mw-chronicle-card__activity {
        margin: 0;
        color: var(--mw-text-muted);
        font-size: var(--mw-font-size-sm);
      }
      mat-card-actions {
        display: flex;
        flex-wrap: wrap;
        gap: var(--mw-space-2);
        padding: var(--mw-space-4);
      }
    `,
  ],
})
export class ChronicleCardComponent {
  readonly chronicle = input.required<ChildChronicle>();
  readonly canPrompt = input(true);
  readonly selectChronicle = output<string>();

  readonly memoryCountLabel = computed(
    () =>
      `${this.chronicle().memoryCount} ${this.chronicle().memoryCount === 1 ? 'memory' : 'memories'}`,
  );
}
