import { ChangeDetectionStrategy, Component, OnInit, inject } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatSelectModule } from '@angular/material/select';
import { RouterLink } from '@angular/router';
import {
  EmptyStateComponent,
  ErrorStateComponent,
  LoadingStateComponent,
  PageHeaderComponent,
  StatusBannerComponent,
} from '@memorywell/web-lib-ui';
import { ChronicleCardComponent } from './chronicle-card.component';
import { DashboardStore } from './dashboard-store';
import { RecentActivityFeedComponent } from './recent-activity-feed.component';

@Component({
  selector: 'mw-dashboard',
  standalone: true,
  providers: [DashboardStore],
  imports: [
    RouterLink,
    MatButtonModule,
    MatFormFieldModule,
    MatSelectModule,
    PageHeaderComponent,
    StatusBannerComponent,
    EmptyStateComponent,
    ErrorStateComponent,
    LoadingStateComponent,
    ChronicleCardComponent,
    RecentActivityFeedComponent,
  ],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <mw-page-header
      title="Household & Chronicles"
      [subtitle]="store.activeHousehold()?.name ?? 'Select a household to explore.'"
    >
      @if (store.households().length > 1) {
        <mat-form-field appearance="outline" class="household-field">
          <mat-label>Household</mat-label>
          <mat-select
            [value]="store.activeHouseholdId()"
            (selectionChange)="store.onHouseholdChange($event.value)"
          >
            @for (household of store.households(); track household.id) {
              <mat-option [value]="household.id">{{ household.name }}</mat-option>
            }
          </mat-select>
        </mat-form-field>
      }
      @if (store.isOwner() && store.pendingReviews() > 0) {
        <a mat-stroked-button color="primary" routerLink="/review">
          Pending reviews ({{ store.pendingReviews() }})
        </a>
      }
      @if (store.isOwner()) {
        <button
          mat-stroked-button
          type="button"
          [disabled]="store.busy()"
          (click)="store.createHousehold()"
        >
          New household
        </button>
      }
      @if (store.isOwner() && store.activeHouseholdId()) {
        <button
          mat-stroked-button
          type="button"
          [disabled]="store.busy()"
          (click)="store.createChronicle()"
        >
          New chronicle
        </button>
      }
      @if (store.canContribute()) {
        <a mat-flat-button color="primary" routerLink="/capture">Capture Memory</a>
      }
    </mw-page-header>

    <mw-status-banner [message]="store.feedback().message" [tone]="store.feedback().tone" />

    @if (store.loading()) {
      <mw-loading-state title="Loading dashboard…" />
    } @else if (store.loadError()) {
      <mw-error-state
        title="Dashboard unavailable"
        [description]="store.loadError() ?? ''"
        [retryable]="true"
        (retry)="store.init()"
      />
    } @else if (store.households().length === 0) {
      <mw-empty-state
        title="No households yet"
        description="Create a household to start your first family chronicle."
      >
        @if (store.isOwner()) {
          <button
            mat-flat-button
            color="primary"
            type="button"
            [disabled]="store.busy()"
            (click)="store.createHousehold()"
          >
            Create household
          </button>
          <a mat-stroked-button routerLink="/admin">Open Admin</a>
        }
      </mw-empty-state>
    } @else {
      <div class="overview-layout">
        <section class="chronicles-section">
          @if (store.chronicles().length === 0) {
            <mw-empty-state
              title="No chronicles yet"
              description="Create a chronicle for this household to start capturing memories."
            >
              @if (store.isOwner()) {
                <button
                  mat-flat-button
                  color="primary"
                  type="button"
                  [disabled]="store.busy()"
                  (click)="store.createChronicle()"
                >
                  Create chronicle
                </button>
                <a mat-stroked-button routerLink="/admin">Open Admin</a>
              }
            </mw-empty-state>
          } @else {
            <div class="chronicle-grid">
              @for (chronicle of store.chronicles(); track chronicle.id) {
                <mw-chronicle-card
                  [chronicle]="chronicle"
                  [canPrompt]="store.canContribute()"
                  (selectChronicle)="store.selectChronicle($event)"
                />
              }
            </div>
          }
        </section>

        <mw-recent-activity-feed
          [memories]="store.recentMemories()"
          [loading]="store.loadingActivity()"
          [error]="store.activityError()"
          [hasMore]="store.hasMore()"
          [canManagePrivacy]="store.canManagePrivacy()"
          (retry)="store.reloadActivity()"
          (showMore)="store.showMore()"
          (togglePrivacy)="store.toggleMemoryPrivacy($event)"
        />
      </div>
    }
  `,
  styles: [
    `
      .household-field {
        min-width: 200px;
        max-width: 100%;
      }
      .overview-layout {
        display: grid;
        grid-template-columns: minmax(0, 1fr);
        gap: 1.5rem;
      }
      .chronicles-section {
        min-width: 0;
      }
      @media (min-width: 960px) {
        .overview-layout {
          grid-template-columns: minmax(0, 2fr) minmax(0, 1fr);
        }
      }
      .chronicle-grid {
        display: grid;
        grid-template-columns: repeat(auto-fill, minmax(min(17.5rem, 100%), 1fr));
        gap: 1rem;
      }
    `,
  ],
})
export class DashboardComponent implements OnInit {
  readonly store = inject(DashboardStore);

  async ngOnInit(): Promise<void> {
    await this.store.init();
  }
}
