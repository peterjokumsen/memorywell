import { ChangeDetectionStrategy, Component, computed, input, output } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { MatCardModule } from '@angular/material/card';
import { RouterLink } from '@angular/router';
import type { ChildChronicle } from '@memorywell/ts-lib-domain';
import { formatReadableDate } from '../utils/format-date';
import { ContributorAvatarComponent, contributorInitials } from './contributor-avatar.component';

@Component({
  selector: 'mw-chronicle-card',
  standalone: true,
  imports: [RouterLink, MatButtonModule, MatCardModule, ContributorAvatarComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <mat-card appearance="outlined" class="mw-chronicle-card">
      <div class="mw-chronicle-card__cover" aria-hidden="true">
        @if (chronicle().avatar) {
          <img class="mw-chronicle-card__cover-image" [src]="chronicle().avatar" alt="" />
        } @else {
          <span class="mw-chronicle-card__cover-initials">{{ initials() }}</span>
        }
        <span class="mw-chronicle-card__cover-stitch"></span>
      </div>
      <div class="mw-chronicle-card__body">
        <div class="mw-chronicle-card__header">
          @if (chronicle().avatar) {
            <img
              class="mw-chronicle-card__avatar-image"
              [src]="chronicle().avatar"
              [alt]="chronicle().name + ' profile'"
            />
          } @else {
            <mw-contributor-avatar [name]="chronicle().name" size="lg" />
          }
          <div class="mw-chronicle-card__byline">
            <h3 class="mw-chronicle-card__title">{{ chronicle().name }}</h3>
            <p class="mw-chronicle-card__meta">
              <span class="mw-chronicle-card__chip">{{ chronicle().age }}</span>
              <span class="mw-chronicle-card__chip">{{ memoryCountLabel() }}</span>
            </p>
          </div>
        </div>
        <mat-card-content class="mw-chronicle-card__content">
          <p class="mw-chronicle-card__activity">Last activity: {{ lastActivityLabel() }}</p>
          <ng-content />
        </mat-card-content>
      </div>
      <mat-card-actions class="mw-chronicle-card__actions">
        <a
          mat-flat-button
          color="primary"
          routerLink="/timeline"
          (click)="selectChronicle.emit(chronicle().id)"
        >
          View Timeline
        </a>
        @if (canPrompt()) {
          <a mat-stroked-button routerLink="/chat" (click)="selectChronicle.emit(chronicle().id)">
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
        overflow: hidden;
        border: 1px solid var(--mw-border);
        border-radius: var(--mw-radius-card);
        background: var(--mw-surface);
        box-shadow: var(--mw-elevation-1);
        overflow-wrap: anywhere;
      }
      .mw-chronicle-card__cover {
        position: relative;
        display: flex;
        align-items: flex-end;
        min-height: 4.5rem;
        padding: var(--mw-space-3) var(--mw-space-4);
        background:
          radial-gradient(circle at 88% 20%, var(--mw-surface) 0 1.25rem, transparent 1.3rem),
          linear-gradient(135deg, var(--mw-primary-soft), var(--mw-surface-variant));
        border-bottom: 1px solid var(--mw-border);
      }
      .mw-chronicle-card__cover-image {
        width: 100%;
        height: 100%;
        object-fit: cover;
        border-radius: var(--mw-radius-md);
      }
      .mw-chronicle-card__cover-initials {
        display: inline-flex;
        align-items: center;
        justify-content: center;
        width: 2.75rem;
        height: 2.75rem;
        border: 2px solid var(--mw-surface);
        border-radius: var(--mw-radius-pill);
        background: var(--mw-accent);
        color: var(--mw-on-accent);
        font-family: var(--mw-font-display);
        font-size: var(--mw-font-size-lg);
        font-weight: var(--mw-font-weight-bold);
        box-shadow: var(--mw-elevation-1);
      }
      .mw-chronicle-card__cover-stitch {
        position: absolute;
        right: var(--mw-space-4);
        bottom: var(--mw-space-3);
        left: var(--mw-space-4);
        height: 1px;
        background: repeating-linear-gradient(
          to right,
          var(--mw-border-strong) 0 6px,
          transparent 6px 12px
        );
        opacity: 0.45;
      }
      .mw-chronicle-card__body {
        display: flex;
        flex: 1 1 auto;
        flex-direction: column;
        min-width: 0;
      }
      .mw-chronicle-card__header {
        display: flex;
        align-items: center;
        gap: var(--mw-space-3);
        padding: var(--mw-space-4) var(--mw-space-4) 0;
        min-width: 0;
      }
      .mw-chronicle-card__avatar-image {
        flex: 0 0 auto;
        width: 3rem;
        height: 3rem;
        object-fit: cover;
        border-radius: var(--mw-radius-pill);
      }
      .mw-chronicle-card__byline {
        min-width: 0;
      }
      .mw-chronicle-card__title {
        margin: 0;
        font-size: var(--mw-font-size-xl);
        font-weight: var(--mw-font-weight-semibold);
        overflow-wrap: anywhere;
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
      .mw-chronicle-card__content {
        flex: 1 1 auto;
        padding: var(--mw-space-3) var(--mw-space-4) var(--mw-space-4);
      }
      .mw-chronicle-card__activity {
        margin: 0;
        color: var(--mw-text-muted);
        font-size: var(--mw-font-size-sm);
      }
      .mw-chronicle-card__actions {
        display: flex;
        flex-wrap: wrap;
        gap: var(--mw-space-2);
        padding: var(--mw-space-4);
        padding-top: 0;
      }
      .mw-chronicle-card__actions a {
        min-height: var(--mw-touch-target);
      }
    `,
  ],
})
export class ChronicleCardComponent {
  readonly chronicle = input.required<ChildChronicle>();
  readonly canPrompt = input(true);
  readonly selectChronicle = output<string>();

  readonly initials = computed(() => contributorInitials(this.chronicle().name));
  readonly memoryCountLabel = computed(
    () =>
      `${this.chronicle().memoryCount} ${this.chronicle().memoryCount === 1 ? 'memory' : 'memories'}`,
  );
  readonly lastActivityLabel = computed(() => {
    const value = this.chronicle().lastActivity?.trim();
    return value ? formatReadableDate(value) : 'No memories yet';
  });
}
