import { ChangeDetectionStrategy, Component, input, output } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import type { Memory } from '@memorywell/ts-lib-domain';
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
    EmptyStateComponent,
    ErrorStateComponent,
    LoadingStateComponent,
    MemoryCardComponent,
  ],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <section class="activity-section">
      <h2 class="section-title">Recent activity</h2>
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
          description="Capture a memory to see recent activity here."
        />
      } @else {
        <div class="activity-list">
          @for (memory of memories(); track memory.id) {
            <mw-memory-card
              [memory]="memory"
              [canTogglePrivacy]="canManagePrivacy()"
              (togglePrivacy)="togglePrivacy.emit($event)"
            />
          }
        </div>
        @if (hasMore()) {
          <button mat-stroked-button class="show-more" (click)="showMore.emit()">Show more</button>
        }
      }
    </section>
  `,
  styles: [
    `
      .section-title {
        margin: 0 0 var(--mw-space-3);
        font-family: var(--mw-font-display);
        font-size: var(--mw-font-size-lg);
        font-weight: var(--mw-font-weight-semibold);
        color: var(--mw-text);
      }
      .activity-list {
        display: flex;
        flex-direction: column;
        gap: var(--mw-space-3);
      }
      .show-more {
        margin-top: var(--mw-space-3);
      }
    `,
  ],
})
export class RecentActivityFeedComponent {
  readonly memories = input<Memory[]>([]);
  readonly loading = input<boolean>(false);
  readonly hasMore = input<boolean>(false);
  readonly canManagePrivacy = input<boolean>(false);
  readonly error = input<string | null>(null);
  readonly showMore = output<void>();
  readonly retry = output<void>();
  readonly togglePrivacy = output<Memory>();
}
