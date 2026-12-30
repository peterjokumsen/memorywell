import {
  ChangeDetectionStrategy,
  Component,
  OnChanges,
  SimpleChanges,
  computed,
  input,
  output,
  signal,
} from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { MatCardModule } from '@angular/material/card';
import { MatMenuModule } from '@angular/material/menu';
import { resolveAuthenticatedMediaUrl } from '@memorywell/ts-lib-api-client';
import type { Memory } from '@memorywell/ts-lib-domain';
import { formatReadableDate } from '../utils/format-date';
import { ContributorAvatarComponent } from './contributor-avatar.component';
import { StatusBadgeComponent } from './status-badge.component';

@Component({
  selector: 'mw-memory-card',
  standalone: true,
  imports: [
    MatButtonModule,
    MatCardModule,
    MatMenuModule,
    ContributorAvatarComponent,
    StatusBadgeComponent,
  ],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <mat-card
      appearance="outlined"
      class="mw-memory-card"
      [class.mw-memory-card--content-first]="contentFirst()"
      [class.mw-memory-card--milestone]="!!memory().milestoneChapter"
    >
      @if (!contentFirst()) {
        <div class="mw-memory-card__header">
          <mw-contributor-avatar [name]="memory().authorAlias" />
          <div class="mw-memory-card__byline">
            <h3 class="mw-memory-card__author">{{ memory().authorAlias }}</h3>
            <p class="mw-memory-card__meta">
              {{ memory().authorRelation }} · {{ formattedDate() }}
            </p>
          </div>
        </div>
      }
      <mat-card-content class="mw-memory-card__content">
        @if (photoSrc(); as photoUrl) {
          <img
            class="mw-memory-card__photo"
            [src]="photoUrl"
            [alt]="'Photo shared by ' + memory().authorAlias"
            loading="lazy"
          />
        }
        @if (audioSrc(); as audioUrl) {
          <audio
            class="mw-memory-card__audio"
            controls
            preload="none"
            [src]="audioUrl"
            [attr.aria-label]="'Voice note by ' + memory().authorAlias"
          ></audio>
        }
        <p class="mw-memory-card__text">{{ memory().text }}</p>
        @if (
          memory().milestoneChapter ||
          memory().hasAudio ||
          memory().photoUrl ||
          memory().isPrivate ||
          contextLabel() ||
          (memory().tags?.length ?? 0) > 0
        ) {
          <div class="mw-memory-card__badges">
            @if (contextLabel()) {
              <span class="mw-memory-card__context">{{ contextLabel() }}</span>
            }
            @if (memory().milestoneChapter; as milestone) {
              <span class="mw-memory-card__milestone">
                <span class="mw-memory-card__milestone-icon" aria-hidden="true">✦</span>
                <mw-status-badge [label]="'Milestone: ' + milestone" tone="warning" />
              </span>
            }
            @if (memory().hasAudio) {
              @if (memory().audioDuration; as duration) {
                <mw-status-badge [label]="'Voice ' + duration" tone="info" />
              } @else {
                <mw-status-badge label="Voice note" tone="info" />
              }
            }
            @if (memory().photoUrl) {
              <mw-status-badge label="Photo" tone="info" />
            }
            @if (memory().isPrivate) {
              <mw-status-badge label="Private" tone="warning" />
            }
            @for (tag of memory().tags ?? []; track tag) {
              <mw-status-badge [label]="tag" tone="neutral" />
            }
          </div>
        }
        <ng-content />
        @if (contentFirst()) {
          <div class="mw-memory-card__header mw-memory-card__header--footer">
            <mw-contributor-avatar [name]="memory().authorAlias" size="sm" />
            <div class="mw-memory-card__byline">
              <p class="mw-memory-card__author">{{ memory().authorAlias }}</p>
              <p class="mw-memory-card__meta">
                {{ memory().authorRelation }} · {{ formattedDate() }}
              </p>
            </div>
          </div>
        }
        @if (canTogglePrivacy()) {
          @if (usePrivacyMenu()) {
            <div class="mw-memory-card__actions">
              <button
                mat-stroked-button
                type="button"
                class="mw-memory-card__privacy-menu"
                [matMenuTriggerFor]="privacyMenu"
                [attr.aria-label]="'Memory actions for ' + memory().authorAlias"
              >
                Memory actions
              </button>
              <mat-menu #privacyMenu="matMenu">
                <button mat-menu-item type="button" disabled>
                  Visibility: {{ memory().isPrivate ? 'Private' : 'Shared with family' }}
                </button>
                <button
                  mat-menu-item
                  type="button"
                  class="mw-memory-card__privacy-item"
                  (click)="togglePrivacy.emit(memory())"
                >
                  {{ memory().isPrivate ? 'Make public' : 'Mark private' }}
                </button>
              </mat-menu>
            </div>
          } @else {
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
        }
      </mat-card-content>
    </mat-card>
  `,
  styles: [
    `
      .mw-memory-card {
        border: 1px solid var(--mw-border);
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
      .mw-memory-card__header--footer {
        margin-top: var(--mw-space-4);
        padding: var(--mw-space-3) 0 0;
        border-top: 1px solid var(--mw-border);
      }
      .mw-memory-card__byline {
        min-width: 0;
      }
      .mw-memory-card__author {
        margin: 0;
        font-size: var(--mw-font-size-md);
        font-weight: var(--mw-font-weight-semibold);
      }
      .mw-memory-card__header--footer .mw-memory-card__author {
        font-size: var(--mw-font-size-sm);
      }
      .mw-memory-card__meta {
        margin: var(--mw-space-1) 0 0;
        color: var(--mw-text-muted);
        font-size: var(--mw-font-size-sm);
      }
      .mw-memory-card__header--footer .mw-memory-card__meta {
        margin-top: 0;
      }
      .mw-memory-card__content {
        padding-top: var(--mw-space-3);
      }
      .mw-memory-card--content-first .mw-memory-card__content {
        padding: var(--mw-space-4);
      }
      .mw-memory-card__text {
        margin: 0;
        line-height: var(--mw-line-height-relaxed);
      }
      .mw-memory-card__photo {
        display: block;
        width: 100%;
        max-height: 28rem;
        margin-bottom: var(--mw-space-3);
        border-radius: var(--mw-radius-md);
        object-fit: cover;
        background: var(--mw-surface-variant);
      }
      .mw-memory-card__audio {
        display: block;
        width: 100%;
        max-width: 100%;
        margin-bottom: var(--mw-space-3);
      }
      .mw-memory-card--content-first .mw-memory-card__text {
        font-size: var(--mw-font-size-lg);
        color: var(--mw-text);
      }
      .mw-memory-card--milestone {
        border-left: 4px solid var(--mw-milestone);
      }
      .mw-memory-card__badges {
        display: flex;
        flex-wrap: wrap;
        align-items: center;
        gap: var(--mw-space-2);
        margin-top: var(--mw-space-3);
      }
      .mw-memory-card__milestone {
        display: inline-flex;
        align-items: center;
        gap: var(--mw-space-1);
      }
      .mw-memory-card__milestone-icon {
        color: var(--mw-milestone);
        font-size: var(--mw-font-size-sm);
      }
      .mw-memory-card__context {
        max-width: 100%;
        padding: 0.125rem var(--mw-space-2);
        border-radius: var(--mw-radius-pill);
        background: var(--mw-surface-variant);
        color: var(--mw-text);
        font-size: var(--mw-font-size-xs);
        font-weight: var(--mw-font-weight-semibold);
        line-height: var(--mw-line-height-normal);
        overflow-wrap: anywhere;
      }
      .mw-memory-card__privacy,
      .mw-memory-card__actions {
        margin-top: var(--mw-space-3);
      }
      .mw-memory-card__privacy-menu {
        min-height: var(--mw-touch-target);
      }
    `,
  ],
})
export class MemoryCardComponent implements OnChanges {
  readonly memory = input.required<Memory>();
  readonly canTogglePrivacy = input<boolean>(false);
  readonly contentFirst = input<boolean>(false);
  readonly usePrivacyMenu = input<boolean>(false);
  readonly contextLabel = input<string>('');
  readonly togglePrivacy = output<Memory>();

  readonly formattedDate = computed(() => formatReadableDate(this.memory().date));
  readonly photoSrc = signal<string | null>(null);
  readonly audioSrc = signal<string | null>(null);
  private photoLoadSequence = 0;
  private audioLoadSequence = 0;

  ngOnChanges(changes: SimpleChanges): void {
    if (changes['memory']) {
      this.loadMedia();
    }
  }

  private loadMedia(): void {
    const memory = this.memory();
    this.loadMediaUrl(memory.photoUrl, 'photo');
    this.loadMediaUrl(memory.audioUrl, 'audio');
  }

  private loadMediaUrl(rawUrl: string | undefined, kind: 'photo' | 'audio'): void {
    const sequence = kind === 'photo' ? ++this.photoLoadSequence : ++this.audioLoadSequence;
    const target = kind === 'photo' ? this.photoSrc : this.audioSrc;
    if (!rawUrl) {
      target.set(null);
      return;
    }
    void resolveAuthenticatedMediaUrl(rawUrl).then((resolved) => {
      const current = kind === 'photo' ? this.photoLoadSequence : this.audioLoadSequence;
      if (sequence === current) {
        target.set(resolved);
      }
    });
  }
}
