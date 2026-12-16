import { ChangeDetectionStrategy, Component, OnInit, inject, signal } from "@angular/core";
import { MatButtonModule } from "@angular/material/button";
import { MatCardModule } from "@angular/material/card";
import { MatChipsModule } from "@angular/material/chips";
import { defaultBffClient } from "@memorywell/ts-lib-api-client";
import type { ReviewFlag } from "@memorywell/ts-lib-domain";
import { SessionContextService } from "@memorywell/web-lib-auth";
import {
  EmptyStateComponent,
  PageHeaderComponent,
  StatusBannerComponent,
} from "@memorywell/web-lib-ui";

@Component({
  selector: "mw-review",
  standalone: true,
  imports: [
    MatButtonModule,
    MatCardModule,
    MatChipsModule,
    PageHeaderComponent,
    StatusBannerComponent,
    EmptyStateComponent,
  ],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <mw-page-header
      title="Owner & Guardian Review"
      subtitle="Review flagged memories and alias requests before they appear in the chronicle."
    />

    <mw-status-banner [message]="error()" tone="error" />

    @if (loading()) {
      <p>Loading review queue…</p>
    } @else if (flags().length === 0) {
      <mw-empty-state
        title="All clear"
        description="There are no pending Guardian flags or alias reviews."
      />
    } @else {
      <div class="flag-list">
        @for (flag of flags(); track flag.id) {
          <mat-card appearance="outlined" class="flag-card">
            <mat-card-header>
              <mat-card-title
                >{{ flag.type === "alias" ? "Alias Request" : "Memory Flag" }} ·
                {{ flag.authorAlias }}</mat-card-title
              >
              <mat-card-subtitle>{{ flag.reason }} (score {{ flag.score }})</mat-card-subtitle>
            </mat-card-header>
            <mat-card-content>
              <p>{{ flag.contentPreview }}</p>
              <mat-chip>{{ flag.status }}</mat-chip>
            </mat-card-content>
            <mat-card-actions>
              <button mat-flat-button color="primary" (click)="resolve(flag.id, 'approved')">
                Approve
              </button>
              <button mat-stroked-button (click)="resolve(flag.id, 'dismissed')">Dismiss</button>
              <button mat-button color="warn" (click)="resolve(flag.id, 'hidden')">Hide</button>
            </mat-card-actions>
          </mat-card>
        }
      </div>
    }
  `,
  styles: [
    `
      .flag-list {
        display: flex;
        flex-direction: column;
        gap: 1rem;
      }
      .flag-card {
        border-radius: var(--mw-radius-card);
      }
      mat-card-actions {
        display: flex;
        gap: 0.5rem;
        padding: 0.75rem 1rem;
      }
    `,
  ],
})
export class ReviewComponent implements OnInit {
  private readonly session = inject(SessionContextService);
  readonly flags = signal<ReviewFlag[]>([]);
  readonly loading = signal(false);
  readonly error = signal<string | null>(null);

  async ngOnInit(): Promise<void> {
    this.loading.set(true);
    try {
      const householdId = this.session.activeHouseholdId() ?? undefined;
      this.flags.set(await defaultBffClient.listFlags(householdId));
    } catch (err) {
      this.error.set(err instanceof Error ? err.message : "Failed to load review queue");
    } finally {
      this.loading.set(false);
    }
  }

  async resolve(id: string, status: ReviewFlag["status"]): Promise<void> {
    try {
      const updated = await defaultBffClient.updateFlagStatus(id, status);
      this.flags.update((items) => items.map((f) => (f.id === id ? updated : f)));
    } catch (err) {
      this.error.set(err instanceof Error ? err.message : "Failed to update flag");
    }
  }
}
