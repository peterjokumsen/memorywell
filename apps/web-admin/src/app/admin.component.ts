import { ChangeDetectionStrategy, Component, OnInit, inject } from '@angular/core';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatSelectModule } from '@angular/material/select';
import { PageHeaderComponent, StatusBannerComponent } from '@memorywell/web-lib-ui';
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
    PageHeaderComponent,
    StatusBannerComponent,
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
      <p role="status">Loading administration…</p>
    } @else {
      <div class="admin-grid">
        <mw-households-card
          [households]="store.households()"
          [activeHouseholdId]="store.activeHouseholdId()"
          [busy]="store.busy()"
          (create)="store.createHousehold()"
          (selectHousehold)="store.selectHousehold($event)"
          (edit)="store.editHousehold($event)"
        />
        <mw-chronicles-card
          [chronicles]="store.chronicles()"
          [activeHousehold]="store.activeHousehold()"
          [busy]="store.busy()"
          (create)="store.createChronicle()"
          (edit)="store.editChronicle($event)"
        />
        <mw-contributors-card
          [contributors]="store.contributors()"
          [activeChronicleId]="store.activeChronicleId()"
          [hasActiveHousehold]="store.activeHouseholdId() !== null"
          [busy]="store.busy()"
          (create)="store.createContributor()"
          (edit)="store.editContributor($event)"
        />
        <mw-invitations-card
          [invites]="store.invites()"
          [hasActiveHousehold]="store.activeHouseholdId() !== null"
          [busy]="store.busy()"
          (create)="store.createInvitation()"
          (revoke)="store.revokeInvitation($event)"
        />
      </div>
    }
  `,
  styles: [
    `
      .household-field {
        min-width: min(200px, 100%);
      }
      .admin-grid {
        display: grid;
        grid-template-columns: repeat(auto-fit, minmax(min(100%, 320px), 1fr));
        gap: 1.5rem;
        min-width: 0;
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
