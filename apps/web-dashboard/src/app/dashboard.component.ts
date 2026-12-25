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
      title="Your Family"
      [subtitle]="store.activeHousehold()?.name ?? 'Select a household to explore.'"
    >
      @if (store.canContribute() && store.chronicles().length > 0) {
        <a mat-flat-button color="primary" routerLink="/capture" class="capture-action">
          Capture Memory
        </a>
      }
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
        title="No household linked yet"
        description="This account is signed in, but we couldn't find a household to open. If you have an invitation, claim it below. Otherwise refresh your session or ask a household owner to check your access."
      >
        <a mat-flat-button color="primary" routerLink="/invite">Claim an invitation</a>
        <button
          mat-stroked-button
          type="button"
          [disabled]="store.loading()"
          (click)="store.refreshSession()"
        >
          Refresh session
        </button>
      </mw-empty-state>
    } @else {
      <div class="dashboard-sections">
        <section class="chronicles-section" aria-labelledby="chronicles-heading">
          <div class="section-header">
            <div class="section-heading">
              <p class="section-eyebrow">Family chronicles</p>
              <h2 id="chronicles-heading" class="section-title">Chronicles</h2>
            </div>
            @if (store.chronicles().length > 0) {
              <p class="chronicle-count">
                {{ store.chronicles().length }}
                {{ store.chronicles().length === 1 ? 'chronicle' : 'chronicles' }}
              </p>
            }
          </div>

          @if (store.chronicles().length === 0) {
            <mw-empty-state
              title="No chronicles yet"
              [description]="
                store.isOwner()
                  ? 'Create a chronicle for this household to start capturing memories.'
                  : 'A household owner can create a chronicle for this household.'
              "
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
            <div
              class="chronicle-grid"
              [class.chronicle-grid--single]="store.chronicles().length === 1"
            >
              @for (chronicle of store.chronicles(); track chronicle.id) {
                <mw-chronicle-card
                  [chronicle]="chronicle"
                  [canPrompt]="false"
                  (selectChronicle)="store.selectChronicle($event)"
                />
              }
            </div>
          }
        </section>

        <mw-recent-activity-feed
          [memories]="store.recentMemories()"
          [chronicles]="store.chronicles()"
          [loading]="store.loadingActivity()"
          [error]="store.activityError()"
          [hasMore]="store.hasMore()"
          [canManagePrivacy]="store.canManagePrivacy()"
          [canPrompt]="store.canContribute()"
          [canContribute]="store.canContribute()"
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
      .dashboard-sections {
        display: flex;
        flex-direction: column;
        gap: var(--mw-space-10);
        min-width: 0;
      }
      .chronicles-section {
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
      .chronicle-count {
        margin: 0;
        color: var(--mw-text-muted);
        font-size: var(--mw-font-size-sm);
      }
      .chronicle-grid {
        display: grid;
        grid-template-columns: repeat(auto-fit, minmax(min(21rem, 100%), 1fr));
        gap: var(--mw-space-5);
        align-items: stretch;
      }
      .chronicle-grid--single {
        grid-template-columns: minmax(0, 1fr);
      }
      @media (max-width: 640px) {
        .dashboard-sections {
          gap: var(--mw-space-8);
        }
        .chronicle-grid {
          gap: var(--mw-space-4);
        }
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
