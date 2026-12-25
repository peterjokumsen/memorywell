import { ChangeDetectionStrategy, Component, OnInit, inject } from '@angular/core';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatSelectModule } from '@angular/material/select';
import { MatTabsModule } from '@angular/material/tabs';
import {
  ErrorStateComponent,
  LoadingStateComponent,
  PageHeaderComponent,
  StatusBannerComponent,
} from '@memorywell/web-lib-ui';
import { AdminStore } from './admin-store';
import { ChroniclesCardComponent } from './components/chronicles-card.component';
import { ContributorsCardComponent } from './components/contributors-card.component';
import { HouseholdsCardComponent } from './components/households-card.component';
import { InvitationsCardComponent } from './components/invitations-card.component';

@Component({
  selector: 'mw-admin',
  standalone: true,
  providers: [AdminStore],
  imports: [
    MatFormFieldModule,
    MatSelectModule,
    MatTabsModule,
    PageHeaderComponent,
    StatusBannerComponent,
    LoadingStateComponent,
    ErrorStateComponent,
    HouseholdsCardComponent,
    ChroniclesCardComponent,
    ContributorsCardComponent,
    InvitationsCardComponent,
  ],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <mw-page-header
      title="Circle & Administration"
      subtitle="Manage households, chronicles, contributors, roles, and invitations."
    >
      @if (store.households().length > 0) {
        <mat-form-field appearance="outline" class="household-field">
          <mat-label>Active household</mat-label>
          <mat-select
            [value]="store.activeHouseholdId()"
            (selectionChange)="store.selectHousehold($event.value)"
            aria-label="Active household"
          >
            @for (household of store.households(); track household.id) {
              <mat-option [value]="household.id">{{ household.name }}</mat-option>
            }
          </mat-select>
        </mat-form-field>
      }
    </mw-page-header>

    <mw-status-banner [message]="store.feedback().message" [tone]="store.feedback().tone" />

    @if (store.loading()) {
      <mw-loading-state title="Loading administration…" />
    } @else if (store.loadError()) {
      <mw-error-state
        title="Administration unavailable"
        [description]="store.loadError() ?? ''"
        [retryable]="true"
        (retry)="store.init()"
      />
    } @else {
      <mat-tab-group
        class="admin-tabs"
        [preserveContent]="true"
        [animationDuration]="'0ms'"
        aria-label="Administration sections"
      >
        <mat-tab [label]="'Households (' + store.households().length + ')'">
          <div class="admin-tab-panel">
            <mw-households-card
              [households]="store.households()"
              [activeHouseholdId]="store.activeHouseholdId()"
              [busy]="store.busy()"
              (selectHousehold)="store.selectHousehold($event)"
              (edit)="store.editHousehold($event)"
            />
          </div>
        </mat-tab>
        <mat-tab [label]="'Chronicles (' + store.chronicles().length + ')'">
          <div class="admin-tab-panel">
            <mw-chronicles-card
              [chronicles]="store.chronicles()"
              [activeHousehold]="store.activeHousehold()"
              [busy]="store.busy()"
              (create)="store.createChronicle()"
              (edit)="store.editChronicle($event)"
            />
          </div>
        </mat-tab>
        <mat-tab [label]="'Contributors (' + store.contributors().length + ')'">
          <div class="admin-tab-panel">
            <mw-contributors-card
              [contributors]="store.contributors()"
              [activeChronicleId]="store.activeChronicleId()"
              [hasActiveHousehold]="store.activeHouseholdId() !== null"
              [busy]="store.busy()"
              (create)="store.createContributor()"
              (edit)="store.editContributor($event)"
            />
          </div>
        </mat-tab>
        <mat-tab [label]="'Invitations (' + store.invites().length + ')'">
          <div class="admin-tab-panel">
            <mw-invitations-card
              [invites]="store.invites()"
              [hasActiveHousehold]="store.activeHouseholdId() !== null"
              [busy]="store.busy()"
              (create)="store.createInvitation()"
              (revoke)="store.revokeInvitation($event)"
            />
          </div>
        </mat-tab>
      </mat-tab-group>
    }
  `,
  styles: [
    `
      .household-field {
        min-width: 200px;
        max-width: 100%;
      }
      .admin-tabs {
        min-width: 0;
      }
      .admin-tab-panel {
        padding-top: var(--mw-space-4);
        min-width: 0;
      }
      @media (max-width: 640px) {
        .admin-tabs {
          --mat-tab-header-label-text-size: 0.78rem;
        }
      }
    `,
  ],
})
export class AdminComponent implements OnInit {
  readonly store = inject(AdminStore);

  async ngOnInit(): Promise<void> {
    await this.store.init();
  }
}
