import { ChangeDetectionStrategy, Component, OnInit, inject, signal } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { MatCardModule } from '@angular/material/card';
import { RouterLink } from '@angular/router';
import { defaultBffClient } from '@memorywell/ts-lib-api-client';
import { SessionContextService } from '@memorywell/web-lib-auth';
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
    PageHeaderComponent,
    StatusBannerComponent,
    EmptyStateComponent,
  ],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <mw-page-header
      title="Household & Chronicles"
      subtitle="Select a child's chronicle to explore or add a new memory."
    >
      <a mat-flat-button color="primary" routerLink="/capture">Capture Memory</a>
    </mw-page-header>

    <mw-status-banner [message]="error()" tone="error" />

    @if (loading()) {
      <p>Loading chronicles…</p>
    } @else if (session.chronicles().length === 0) {
      <mw-empty-state
        title="No chronicles yet"
        description="Create a household and chronicle in Admin or connect your BFF to get started."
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
  `,
  styles: [
    `
      .chronicle-grid {
        display: grid;
        grid-template-columns: repeat(auto-fill, minmax(280px, 1fr));
        gap: 1rem;
      }
      .chronicle-card {
        border-radius: var(--mw-radius-card);
      }
      .activity {
        color: var(--mw-text-muted);
        margin-top: 0.5rem;
      }
      mat-card-actions {
        display: flex;
        gap: 0.5rem;
        padding: 0.75rem 1rem;
      }
    `,
  ],
})
export class DashboardComponent implements OnInit {
  readonly session = inject(SessionContextService);
  readonly loading = signal(false);
  readonly error = signal<string | null>(null);

  async ngOnInit(): Promise<void> {
    this.loading.set(true);
    this.error.set(null);
    try {
      const households = await defaultBffClient.listHouseholds();
      this.session.setHouseholds(households);
      const householdId = this.session.activeHouseholdId();
      if (householdId) {
        const chronicles = await defaultBffClient.listChronicles(householdId);
        this.session.setChronicles(chronicles);
      }
    } catch (err) {
      this.error.set(err instanceof Error ? err.message : 'Failed to load dashboard');
    } finally {
      this.loading.set(false);
    }
  }
}
