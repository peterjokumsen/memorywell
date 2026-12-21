import { ChangeDetectionStrategy, Component, input, output } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { MatCardModule } from '@angular/material/card';
import type { Memory } from '@memorywell/ts-lib-domain';
import { EmptyStateComponent } from '@memorywell/web-lib-ui';

@Component({
  selector: 'mw-recent-activity-feed',
  standalone: true,
  imports: [MatButtonModule, MatCardModule, EmptyStateComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <section class="activity-section">
      <h2 class="section-title">Recent activity</h2>
      @if (loading()) {
        <p>Loading activity…</p>
      } @else if (memories().length === 0) {
        <mw-empty-state
          title="No memories yet"
          description="Capture a memory to see recent activity here."
        />
      } @else {
        <div class="activity-list">
          @for (memory of memories(); track memory.id) {
            <mat-card appearance="outlined" class="activity-card">
              <mat-card-header>
                <mat-card-title>{{ memory.authorAlias }}</mat-card-title>
                <mat-card-subtitle>{{ memory.date }}</mat-card-subtitle>
              </mat-card-header>
              <mat-card-content>
                <p class="memory-text">{{ memory.text }}</p>
                @if (memory.milestoneChapter) {
                  <span class="milestone">{{ memory.milestoneChapter }}</span>
                }
              </mat-card-content>
            </mat-card>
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
        margin: 0 0 0.75rem;
        font-size: 1.125rem;
        font-weight: 600;
        color: var(--mw-text);
      }
      .activity-list {
        display: flex;
        flex-direction: column;
        gap: 0.75rem;
      }
      .activity-card {
        border-radius: var(--mw-radius-card);
      }
      .memory-text {
        color: var(--mw-text-muted);
        margin: 0.75rem 0;
        line-height: 1.5;
        overflow-wrap: anywhere;
      }
      .milestone {
        display: inline-block;
        font-size: 0.75rem;
        color: var(--mw-text-muted);
      }
      .show-more {
        margin-top: 0.75rem;
      }
    `,
  ],
})
export class RecentActivityFeedComponent {
  readonly memories = input<Memory[]>([]);
  readonly loading = input<boolean>(false);
  readonly hasMore = input<boolean>(false);
  readonly showMore = output<void>();
}
