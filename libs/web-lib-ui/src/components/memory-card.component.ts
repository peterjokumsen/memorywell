import { ChangeDetectionStrategy, Component, input, output } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { MatCardModule } from '@angular/material/card';
import type { Memory } from '@memorywell/ts-lib-domain';
import { ContributorAvatarComponent } from './contributor-avatar.component';
import { StatusBadgeComponent } from './status-badge.component';

@Component({
  selector: 'mw-memory-card',
  standalone: true,
  imports: [MatButtonModule, MatCardModule, ContributorAvatarComponent, StatusBadgeComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <mat-card appearance="outlined" class="mw-memory-card">
      <div class="mw-memory-card__header">
        <mw-contributor-avatar [name]="memory().authorAlias" />
        <div class="mw-memory-card__byline">
          <h3 class="mw-memory-card__author">{{ memory().authorAlias }}</h3>
          <p class="mw-memory-card__meta">{{ memory().authorRelation }} · {{ memory().date }}</p>
        </div>
      </div>
      <mat-card-content class="mw-memory-card__content">
        <p class="mw-memory-card__text">{{ memory().text }}</p>
        @if (memory().milestoneChapter || memory().hasAudio || (memory().tags?.length ?? 0) > 0) {
          <div class="mw-memory-card__badges">
            @if (memory().milestoneChapter; as milestone) {
              <mw-status-badge [label]="milestone" tone="warning" />
            }
            @if (memory().hasAudio) {
              @if (memory().audioDuration; as duration) {
                <mw-status-badge [label]="'Voice ' + duration" tone="info" />
              } @else {
                <mw-status-badge label="Voice note" tone="info" />
              }
            }
            @if (memory().isPrivate) {
              <mw-status-badge label="Private" tone="warning" />
            }
            @for (tag of memory().tags ?? []; track tag) {
              <mw-status-badge [label]="tag" tone="neutral" />
            }
          </div>
        } @else if (memory().isPrivate) {
          <div class="mw-memory-card__badges">
            <mw-status-badge label="Private" tone="warning" />
          </div>
        }
        @if (canTogglePrivacy()) {
          <button
            mat-stroked-button
            type="button"
            class="mw-memory-card__privacy"
            [attr.aria-pressed]="memory().isPrivate ?? false"
            (click)="togglePrivacy.emit(memory())"
          >
            {{ memory().isPrivate ? 'Make public' : 'Mark private' }}
          </button>
        }
        <ng-content />
      </mat-card-content>
    </mat-card>
  `,
  styles: [
    `
      .mw-memory-card {
        border-radius: var(--mw-radius-card);
        background: var(--mw-surface);
        box-shadow: var(--mw-elevation-1);
        overflow-wrap: anywhere;
      }
      .mw-memory-card__header {
        display: flex;
        align-items: center;
        gap: var(--mw-space-3);
        padding: var(--mw-space-4) var(--mw-space-4) 0;
        min-width: 0;
      }
      .mw-memory-card__byline {
        min-width: 0;
      }
      .mw-memory-card__author {
        margin: 0;
        font-size: var(--mw-font-size-md);
        font-weight: var(--mw-font-weight-semibold);
      }
      .mw-memory-card__meta {
        margin: var(--mw-space-1) 0 0;
        color: var(--mw-text-muted);
        font-size: var(--mw-font-size-sm);
      }
      .mw-memory-card__content {
        padding-top: var(--mw-space-3);
      }
      .mw-memory-card__text {
        margin: 0;
        line-height: var(--mw-line-height-relaxed);
      }
      .mw-memory-card__badges {
        display: flex;
        flex-wrap: wrap;
        gap: var(--mw-space-2);
        margin-top: var(--mw-space-3);
      }
      .mw-memory-card__privacy {
        margin-top: var(--mw-space-3);
      }
    `,
  ],
})
export class MemoryCardComponent {
  readonly memory = input.required<Memory>();
  readonly canTogglePrivacy = input<boolean>(false);
  readonly togglePrivacy = output<Memory>();
}
