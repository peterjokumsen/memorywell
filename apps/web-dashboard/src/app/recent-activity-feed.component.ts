import { ChangeDetectionStrategy, Component, input, output } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { RouterLink } from '@angular/router';
import type { ChildChronicle, Memory } from '@memorywell/ts-lib-domain';
import {
  EmptyStateComponent,
  ErrorStateComponent,
  LoadingStateComponent,
  MemoryCardComponent,
} from '@memorywell/web-lib-ui';

@Component({
  selector: 'mw-recent-activity-feed',
  standalone: true,
  imports: [
    MatButtonModule,
    RouterLink,
    EmptyStateComponent,
    ErrorStateComponent,
    LoadingStateComponent,
    MemoryCardComponent,
  ],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <section class="activity-section" aria-labelledby="recent-moments-heading">
      <div class="section-header">
        <div class="section-heading">
          <p class="section-eyebrow">Across this household</p>
          <h2 id="recent-moments-heading" class="section-title">Recent moments</h2>
        </div>
        @if (canPrompt()) {
          <a mat-stroked-button routerLink="/chat" class="prompter-action">Ask Prompter</a>
        }
      </div>
      @if (loading()) {
        <mw-loading-state title="Loading activity…" />
      } @else if (error()) {
        <mw-error-state
          title="Recent activity unavailable"
          [description]="error() ?? ''"
          [retryable]="true"
          (retry)="retry.emit()"
        />
      } @else if (memories().length === 0) {
        <mw-empty-state
          title="No memories yet"
          description="Recent moments from across this household will appear here as memories are shared. Each child's chronicle count tracks its full archive and can include older or privacy-restricted entries."
        >
          @if (canContribute()) {
            <a mat-flat-button color="primary" routerLink="/capture">Capture a memory</a>
          }
        </mw-empty-state>
      } @else {
        <div class="activity-list">
          @for (memory of memories(); track memory.id) {
            <mw-memory-card
              [memory]="memory"
              [contentFirst]="true"
              [contextLabel]="chronicleLabelFor(memory)"
              [canTogglePrivacy]="canManagePrivacy()"
              [usePrivacyMenu]="true"
              (togglePrivacy)="togglePrivacy.emit($event)"
            />
          }
        </div>
        @if (hasMore()) {
          <button mat-stroked-button class="show-more" type="button" (click)="showMore.emit()">
            Show more
          </button>
        }
      }
    </section>
  `,
  styles: [
    `
      .activity-section {
        min-width: 0;
      }
      .section-header {
        display: flex;
        flex-wrap: wrap;
        align-items: flex-end;
        justify-content: space-between;
        gap: var(--mw-space-3);
        margin-bottom: var(--mw-space-4);
      }
      .section-heading {
        min-width: 0;
      }
      .section-eyebrow {
        margin: 0 0 var(--mw-space-1);
        color: var(--mw-primary);
        font-size: var(--mw-font-size-xs);
        font-weight: var(--mw-font-weight-semibold);
        letter-spacing: var(--mw-letter-spacing-wide);
        text-transform: uppercase;
      }
      .section-title {
        margin: 0;
        font-family: var(--mw-font-display);
        font-size: var(--mw-font-size-2xl);
        font-weight: var(--mw-font-weight-semibold);
        color: var(--mw-text);
      }
      .activity-list {
        display: grid;
        grid-template-columns: repeat(auto-fill, minmax(min(22rem, 100%), 1fr));
        gap: var(--mw-space-4);
        align-items: start;
      }
      .show-more {
        margin-top: var(--mw-space-4);
      }
    `,
  ],
})
export class RecentActivityFeedComponent {
  readonly memories = input<Memory[]>([]);
  readonly chronicles = input<ChildChronicle[]>([]);
  readonly loading = input<boolean>(false);
  readonly hasMore = input<boolean>(false);
  readonly canManagePrivacy = input<boolean>(false);
  readonly canPrompt = input<boolean>(false);
  readonly canContribute = input<boolean>(false);
  readonly error = input<string | null>(null);
  readonly showMore = output<void>();
  readonly retry = output<void>();
  readonly togglePrivacy = output<Memory>();

  chronicleLabelFor(memory: Memory): string {
    const chronicle = this.chronicles().find((item) => item.id === memory.chronicleId);
    return chronicle ? `For ${chronicle.name}` : '';
  }
}
