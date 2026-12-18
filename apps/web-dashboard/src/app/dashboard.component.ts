import {
  ChangeDetectionStrategy,
  Component,
  OnInit,
  computed,
  inject,
  signal,
} from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { MatCardModule } from '@angular/material/card';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatSelectModule } from '@angular/material/select';
import { RouterLink } from '@angular/router';
import { defaultBffClient } from '@memorywell/ts-lib-api-client';
import type { Memory } from '@memorywell/ts-lib-domain';
import { AuthService, SessionContextService } from '@memorywell/web-lib-auth';
import {
  EmptyStateComponent,
  PageHeaderComponent,
  StatusBannerComponent,
} from '@memorywell/web-lib-ui';

@Component({
  selector: 'mw-dashboard',
  standalone: true,
  imports: [
    RouterLink,
    MatButtonModule,
    MatCardModule,
    MatFormFieldModule,
    MatSelectModule,
    PageHeaderComponent,
    StatusBannerComponent,
    EmptyStateComponent,
  ],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <mw-page-header
      title="Household & Chronicles"
      [subtitle]="session.activeHousehold()?.name ?? 'Select a household to explore.'"
    >
      @if (session.households().length > 1) {
        <mat-form-field appearance="outline" class="household-field">
          <mat-label>Household</mat-label>
          <mat-select
            [value]="session.activeHouseholdId()"
            (selectionChange)="onHouseholdChange($event.value)"
          >
            @for (h of session.households(); track h.id) {
              <mat-option [value]="h.id">{{ h.name }}</mat-option>
            }
          </mat-select>
        </mat-form-field>
      }
      @if (isOwner() && pendingReviews() > 0) {
        <a mat-stroked-button color="primary" routerLink="/review">
          Pending reviews ({{ pendingReviews() }})
        </a>
      }
      <a mat-flat-button color="primary" routerLink="/capture">Capture Memory</a>
    </mw-page-header>

    <mw-status-banner [message]="error()" tone="error" />

    @if (loading()) {
      <p>Loading…</p>
    } @else if (session.households().length === 0) {
      <mw-empty-state
        title="No households yet"
        description="Create a household and chronicle in Admin or connect your BFF to get started."
      >
        <a mat-stroked-button routerLink="/admin">Open Admin</a>
      </mw-empty-state>
    } @else {
      <div class="overview-layout">
        <section class="chronicles-section">
          @if (session.chronicles().length === 0) {
            <mw-empty-state
              title="No chronicles yet"
              description="Create a chronicle for this household in Admin to get started."
            >
              <a mat-stroked-button routerLink="/admin">Open Admin</a>
            </mw-empty-state>
          } @else {
            <div class="chronicle-grid">
              @for (chronicle of session.chronicles(); track chronicle.id) {
                <mat-card appearance="outlined" class="chronicle-card">
                  <mat-card-header>
                    <mat-card-title>{{ chronicle.name }}</mat-card-title>
                    <mat-card-subtitle
                      >{{ chronicle.age }} · {{ chronicle.memoryCount }} memories</mat-card-subtitle
                    >
                  </mat-card-header>
                  <mat-card-content>
                    <p class="activity">Last activity: {{ chronicle.lastActivity }}</p>
                  </mat-card-content>
                  <mat-card-actions>
                    <a
                      mat-flat-button
                      color="primary"
                      routerLink="/timeline"
                      (click)="session.selectChronicle(chronicle.id)"
                    >
                      View Timeline
                    </a>
                    <a
                      mat-stroked-button
                      routerLink="/chat"
                      (click)="session.selectChronicle(chronicle.id)"
                    >
                      Ask Prompter
                    </a>
                  </mat-card-actions>
                </mat-card>
              }
            </div>
          }
        </section>

        <aside class="activity-section">
          <h2 class="section-title">Recent activity</h2>
          @if (loadingActivity()) {
            <p>Loading activity…</p>
          } @else if (recentMemories().length === 0) {
            <mw-empty-state
              title="No memories yet"
              description="Capture a memory to see recent activity here."
            />
          } @else {
            <div class="activity-list">
              @for (memory of recentMemories(); track memory.id) {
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
              <button mat-stroked-button class="show-more" (click)="showMore()">Show more</button>
            }
          }
        </aside>
      </div>
    }
  `,
  styles: [
    `
      .household-field {
        min-width: 200px;
      }
      .overview-layout {
        display: grid;
        grid-template-columns: 1fr;
        gap: 1.5rem;
      }
      @media (min-width: 960px) {
        .overview-layout {
          grid-template-columns: 2fr 1fr;
        }
      }
      .chronicle-grid {
        display: grid;
        grid-template-columns: repeat(auto-fill, minmax(280px, 1fr));
        gap: 1rem;
      }
      .chronicle-card,
      .activity-card {
        border-radius: var(--mw-radius-card);
      }
      .activity,
      .memory-text {
        color: var(--mw-text-muted);
        margin: 0.5rem 0;
        line-height: 1.5;
      }
      .memory-text {
        margin: 0.75rem 0;
      }
      mat-card-actions {
        display: flex;
        gap: 0.5rem;
        padding: 0.75rem 1rem;
      }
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
export class DashboardComponent implements OnInit {
  readonly session = inject(SessionContextService);
  readonly auth = inject(AuthService);
  readonly loading = signal(false);
  readonly error = signal<string | null>(null);
  readonly pendingReviews = signal(0);
  readonly allMemories = signal<Memory[]>([]);
  readonly visibleCount = signal(5);
  readonly loadingActivity = signal(false);

  readonly isOwner = computed(() => this.auth.currentRole() === 'Owner');

  readonly recentMemories = computed(() => {
    const sorted = [...this.allMemories()].sort((a, b) =>
      (b.date ?? '').localeCompare(a.date ?? ''),
    );
    return sorted.slice(0, this.visibleCount());
  });

  readonly hasMore = computed(() => this.visibleCount() < this.allMemories().length);

  async ngOnInit(): Promise<void> {
    this.loading.set(true);
    this.error.set(null);
    try {
      const households = await defaultBffClient.listHouseholds();
      this.session.setHouseholds(households);
      const householdId = this.session.activeHouseholdId();
      if (householdId) {
        await this.loadHousehold(householdId);
      }
    } catch (err) {
      this.error.set(err instanceof Error ? err.message : 'Failed to load dashboard');
    } finally {
      this.loading.set(false);
    }
  }

  async onHouseholdChange(householdId: string): Promise<void> {
    this.session.selectHousehold(householdId);
    await this.loadHousehold(householdId);
  }

  async loadHousehold(householdId: string): Promise<void> {
    this.loading.set(true);
    this.error.set(null);
    this.allMemories.set([]);
    this.visibleCount.set(5);
    try {
      const chronicles = await defaultBffClient.listChronicles(householdId);
      this.session.setChronicles(chronicles);

      if (this.isOwner()) {
        const flags = await defaultBffClient.listFlags(householdId);
        this.pendingReviews.set(flags.filter((f) => f.status === 'pending').length);
      } else {
        this.pendingReviews.set(0);
      }

      this.loadingActivity.set(true);
      const memArrays = await Promise.all(
        chronicles.map((c) => defaultBffClient.listMemories(c.id).catch(() => [] as Memory[])),
      );
      this.allMemories.set(memArrays.flat());
    } catch (err) {
      this.error.set(err instanceof Error ? err.message : 'Failed to load household');
    } finally {
      this.loading.set(false);
      this.loadingActivity.set(false);
    }
  }

  showMore(): void {
    this.visibleCount.set(this.visibleCount() + 5);
  }
}
