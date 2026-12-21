import { ChangeDetectionStrategy, Component, OnInit, inject, signal } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { MatCardModule } from '@angular/material/card';
import { MatDialog } from '@angular/material/dialog';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatSelectModule } from '@angular/material/select';
import { defaultBffClient, toUserFacingMessage } from '@memorywell/ts-lib-api-client';
import {
  formatCadenceLabel,
  type ChildChronicle,
  type Contributor,
  type Household,
  type Invite,
} from '@memorywell/ts-lib-domain';
import { SessionContextService } from '@memorywell/web-lib-auth';
import { PageHeaderComponent, StatusBannerComponent } from '@memorywell/web-lib-ui';
import { firstValueFrom } from 'rxjs';
import {
  ChronicleDialogData,
  ChronicleFormDialogComponent,
  ChronicleFormPayload,
} from './chronicle-form.dialog';
import {
  ContributorDialogData,
  ContributorFormDialogComponent,
  ContributorFormPayload,
} from './contributor-form.dialog';
import {
  HouseholdDialogData,
  HouseholdFormDialogComponent,
  HouseholdFormPayload,
} from './household-form.dialog';
import { InviteFormDialogComponent, InviteFormPayload } from './invite-form.dialog';

@Component({
  selector: 'mw-admin',
  standalone: true,
  imports: [
    MatButtonModule,
    MatCardModule,
    MatFormFieldModule,
    MatSelectModule,
    PageHeaderComponent,
    StatusBannerComponent,
  ],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <mw-page-header
      title="Circle & Administration"
      subtitle="Manage households, chronicles, contributors, roles, and invitations."
    >
      @if (session.households().length > 0) {
        <mat-form-field appearance="outline" class="household-field">
          <mat-label>Active household</mat-label>
          <mat-select
            [value]="session.activeHouseholdId()"
            (selectionChange)="selectHousehold($event.value)"
            aria-label="Active household"
          >
            @for (household of session.households(); track household.id) {
              <mat-option [value]="household.id">{{ household.name }}</mat-option>
            }
          </mat-select>
        </mat-form-field>
      }
    </mw-page-header>

    <mw-status-banner [message]="statusMessage()" [tone]="statusTone()" />

    @if (loading()) {
      <p role="status">Loading administration…</p>
    } @else {
      <div class="admin-grid">
        <mat-card appearance="outlined" class="admin-card">
          <mat-card-header>
            <mat-card-title>Households ({{ session.households().length }})</mat-card-title>
          </mat-card-header>
          <mat-card-content>
            <div class="card-toolbar">
              <button
                mat-flat-button
                color="primary"
                type="button"
                [disabled]="busy()"
                (click)="createHousehold()"
              >
                New household
              </button>
            </div>
            @if (session.households().length === 0) {
              <p class="muted">No households yet. Create one to start organizing chronicles.</p>
            } @else {
              <ul class="admin-list" aria-label="Households">
                @for (household of session.households(); track household.id) {
                  <li class="admin-list-item">
                    <div class="item-details">
                      <div class="item-title">
                        <strong>{{ household.name }}</strong>
                        @if (household.id === session.activeHouseholdId()) {
                          <span class="badge">Active</span>
                        }
                      </div>
                    </div>
                    <div class="item-actions">
                      @if (household.id !== session.activeHouseholdId()) {
                        <button
                          mat-button
                          type="button"
                          [disabled]="busy()"
                          [attr.aria-label]="'Make ' + household.name + ' active'"
                          (click)="selectHousehold(household.id)"
                        >
                          Use
                        </button>
                      }
                      <button
                        mat-stroked-button
                        type="button"
                        [disabled]="busy()"
                        [attr.aria-label]="'Edit household ' + household.name"
                        (click)="editHousehold(household)"
                      >
                        Edit
                      </button>
                    </div>
                  </li>
                }
              </ul>
            }
          </mat-card-content>
        </mat-card>

        <mat-card appearance="outlined" class="admin-card">
          <mat-card-header>
            <mat-card-title>
              Chronicles
              @if (session.activeHousehold(); as household) {
                <span class="title-context">for {{ household.name }}</span>
              }
              ({{ chronicles().length }})
            </mat-card-title>
          </mat-card-header>
          <mat-card-content>
            <div class="card-toolbar">
              <button
                mat-flat-button
                color="primary"
                type="button"
                [disabled]="busy() || !session.activeHouseholdId()"
                (click)="createChronicle()"
              >
                New chronicle
              </button>
            </div>
            @if (!session.activeHouseholdId()) {
              <p class="muted">Select or create a household to manage chronicles.</p>
            } @else if (chronicles().length === 0) {
              <p class="muted">No chronicles yet for this household.</p>
            } @else {
              <ul class="admin-list" aria-label="Chronicles">
                @for (chronicle of chronicles(); track chronicle.id) {
                  <li class="admin-list-item">
                    <div class="item-details">
                      <strong>{{ chronicle.name }}</strong>
                      @if (chronicle.age) {
                        <span class="muted">{{ chronicle.age }}</span>
                      }
                    </div>
                    <div class="item-actions">
                      <button
                        mat-stroked-button
                        type="button"
                        [disabled]="busy()"
                        [attr.aria-label]="'Edit chronicle ' + chronicle.name"
                        (click)="editChronicle(chronicle)"
                      >
                        Edit
                      </button>
                    </div>
                  </li>
                }
              </ul>
            }
          </mat-card-content>
        </mat-card>

        <mat-card appearance="outlined" class="admin-card">
          <mat-card-header>
            <mat-card-title>Contributors ({{ contributors().length }})</mat-card-title>
          </mat-card-header>
          <mat-card-content>
            <div class="card-toolbar">
              <button
                mat-flat-button
                color="primary"
                type="button"
                [disabled]="busy() || !session.activeHouseholdId()"
                (click)="createContributor()"
              >
                Add contributor
              </button>
            </div>
            @if (!session.activeHouseholdId()) {
              <p class="muted">Select or create a household to manage contributors.</p>
            } @else if (contributors().length === 0) {
              <p class="muted">No contributors loaded for the active household.</p>
            } @else {
              <ul class="admin-list" aria-label="Contributors">
                @for (contributor of contributors(); track contributor.id) {
                  <li class="admin-list-item">
                    <div class="item-details">
                      <div class="item-title">
                        <strong>{{ contributor.displayAlias }}</strong>
                        <span class="badge">{{ contributor.role }}</span>
                      </div>
                      <span class="muted">
                        {{ contributor.name }} · {{ contributor.canonicalRelation }} ·
                        {{ formatCadence(contributor.cadence) }}
                      </span>
                    </div>
                    <div class="item-actions">
                      <button
                        mat-stroked-button
                        type="button"
                        [disabled]="busy()"
                        [attr.aria-label]="'Edit contributor ' + contributor.displayAlias"
                        (click)="editContributor(contributor)"
                      >
                        Edit
                      </button>
                    </div>
                  </li>
                }
              </ul>
            }
          </mat-card-content>
        </mat-card>

        <mat-card appearance="outlined" class="admin-card">
          <mat-card-header>
            <mat-card-title>Invitations ({{ invites().length }})</mat-card-title>
          </mat-card-header>
          <mat-card-content>
            <div class="card-toolbar">
              <button
                mat-flat-button
                color="primary"
                type="button"
                [disabled]="busy() || !session.activeHouseholdId()"
                (click)="createInvitation()"
              >
                New invitation
              </button>
            </div>
            @if (!session.activeHouseholdId()) {
              <p class="muted">Select or create a household to manage invitations.</p>
            } @else if (invites().length === 0) {
              <p class="muted">No invitations yet for this household.</p>
            } @else {
              <ul class="admin-list" aria-label="Invitations">
                @for (invite of invites(); track invite.id) {
                  <li class="admin-list-item">
                    <div class="item-details">
                      <div class="item-title">
                        <strong>{{ invite.canonicalRelation }}</strong>
                        <span class="badge">{{ invite.role }}</span>
                        <span class="status status--{{ invite.status }}">{{ invite.status }}</span>
                      </div>
                      <span class="muted">
                        @if (invite.displayAlias) {
                          {{ invite.displayAlias }} ·
                        }
                        @if (invite.expiresAt) {
                          Expires {{ invite.expiresAt }}
                        } @else {
                          No expiry set
                        }
                      </span>
                    </div>
                    <div class="item-actions">
                      @if (invite.status === 'pending') {
                        <button
                          mat-stroked-button
                          color="warn"
                          type="button"
                          [disabled]="busy()"
                          [attr.aria-label]="'Revoke invitation for ' + invite.canonicalRelation"
                          (click)="revokeInvitation(invite)"
                        >
                          Revoke
                        </button>
                      }
                    </div>
                  </li>
                }
              </ul>
            }
          </mat-card-content>
        </mat-card>
      </div>
    }
  `,
  styles: [
    `
      .household-field {
        min-width: 200px;
      }
      .admin-grid {
        display: grid;
        grid-template-columns: repeat(auto-fit, minmax(320px, 1fr));
        gap: 1.5rem;
      }
      .admin-card {
        border-radius: var(--mw-radius-card);
      }
      .card-toolbar {
        display: flex;
        justify-content: flex-end;
        margin-bottom: 0.75rem;
      }
      .admin-list {
        display: flex;
        flex-direction: column;
        gap: 0.75rem;
        margin: 0;
        padding: 0;
        list-style: none;
      }
      .admin-list-item {
        display: flex;
        align-items: flex-start;
        justify-content: space-between;
        gap: 0.75rem;
        padding: 0.75rem;
        border: 1px solid var(--mw-border);
        border-radius: 12px;
      }
      .item-details {
        display: flex;
        flex-direction: column;
        gap: 0.25rem;
        min-width: 0;
      }
      .item-title {
        display: flex;
        align-items: center;
        flex-wrap: wrap;
        gap: 0.5rem;
      }
      .item-actions {
        display: flex;
        gap: 0.25rem;
        flex-shrink: 0;
      }
      .title-context {
        color: var(--mw-text-muted);
        font-weight: 400;
      }
      .badge,
      .status {
        display: inline-flex;
        align-items: center;
        padding: 0.125rem 0.5rem;
        border-radius: 999px;
        font-size: 0.75rem;
        background: var(--mw-surface-variant);
        color: var(--mw-text);
      }
      .status--pending {
        background: rgba(209, 128, 87, 0.18);
        color: #8a4b2b;
      }
      .status--claimed {
        background: rgba(56, 142, 60, 0.14);
        color: #2e7d32;
      }
      .status--revoked {
        background: rgba(201, 74, 74, 0.14);
        color: #c94a4a;
      }
      .muted {
        color: var(--mw-text-muted);
      }
      @media (max-width: 640px) {
        .admin-list-item {
          flex-direction: column;
        }
        .item-actions {
          width: 100%;
          justify-content: flex-end;
        }
      }
    `,
  ],
})
export class AdminComponent implements OnInit {
  readonly session = inject(SessionContextService);
  private readonly dialog = inject(MatDialog);
  readonly chronicles = signal<ChildChronicle[]>([]);
  readonly contributors = signal<Contributor[]>([]);
  readonly invites = signal<Invite[]>([]);
  readonly loading = signal(false);
  readonly busy = signal(false);
  readonly statusMessage = signal<string | null>(null);
  readonly statusTone = signal<'info' | 'success' | 'error'>('info');
  readonly formatCadence = formatCadenceLabel;

  async ngOnInit(): Promise<void> {
    this.loading.set(true);
    try {
      const households = await defaultBffClient.listHouseholds();
      this.session.setHouseholds(households);
      await this.loadHouseholdDetails(this.session.activeHouseholdId());
    } catch (err) {
      this.fail(toUserFacingMessage(err, 'We could not load administration. Please try again.'));
    } finally {
      this.loading.set(false);
    }
  }

  async selectHousehold(householdId: string): Promise<void> {
    if (this.busy()) return;
    this.session.selectHousehold(householdId);
    this.session.selectChronicle(null);
    this.clearHouseholdDetails();
    await this.runAction(
      async () => {
        await this.loadHouseholdDetails(householdId);
      },
      'We could not load this household. Please try again.',
      false,
    );
  }

  async createHousehold(): Promise<void> {
    const payload = await this.openHouseholdDialog();
    if (!payload) return;
    await this.runAction(async () => {
      const created = await defaultBffClient.createHousehold(payload.name);
      const households = await defaultBffClient.listHouseholds();
      this.session.setHouseholds(households);
      this.session.selectHousehold(created.id);
      this.session.selectChronicle(null);
      this.clearHouseholdDetails();
      await this.loadHouseholdDetails(created.id);
      this.succeed(`Created household "${created.name}".`);
    }, 'We could not create the household. Please try again.');
  }

  async editHousehold(household: Household): Promise<void> {
    const payload = await this.openHouseholdDialog(household);
    if (!payload) return;
    await this.runAction(async () => {
      const updated = await defaultBffClient.updateHousehold(household.id, { name: payload.name });
      const households = await defaultBffClient.listHouseholds();
      this.session.setHouseholds(households);
      this.succeed(`Updated household "${updated.name}".`);
    }, 'We could not update the household. Please try again.');
  }

  async createChronicle(): Promise<void> {
    const householdId = this.session.activeHouseholdId();
    if (!householdId) {
      this.fail('Select a household before creating a chronicle.');
      return;
    }
    const payload = await this.openChronicleDialog({
      householdName: this.session.activeHousehold()?.name,
    });
    if (!payload) return;
    await this.runAction(async () => {
      const created = await defaultBffClient.createChronicle(
        householdId,
        payload.name,
        payload.age ? { age: payload.age } : {},
      );
      const chronicles = await defaultBffClient.listChronicles(householdId);
      this.chronicles.set(chronicles);
      this.session.setChronicles(chronicles);
      this.session.selectChronicle(created.id);
      this.succeed(`Created chronicle "${created.name}".`);
    }, 'We could not create the chronicle. Please try again.');
  }

  async editChronicle(chronicle: ChildChronicle): Promise<void> {
    const householdId = this.session.activeHouseholdId();
    if (!householdId) {
      this.fail('Select a household before editing a chronicle.');
      return;
    }
    const payload = await this.openChronicleDialog({ chronicle });
    if (!payload) return;
    await this.runAction(async () => {
      const updated = await defaultBffClient.updateChronicle(chronicle.id, payload);
      const chronicles = await defaultBffClient.listChronicles(householdId);
      this.chronicles.set(chronicles);
      this.session.setChronicles(chronicles);
      this.succeed(`Updated chronicle "${updated.name}".`);
    }, 'We could not update the chronicle. Please try again.');
  }

  async createContributor(): Promise<void> {
    const householdId = this.session.activeHouseholdId();
    if (!householdId) {
      this.fail('Select a household before adding a contributor.');
      return;
    }
    const payload = await this.openContributorDialog();
    if (!payload) return;
    await this.runAction(async () => {
      const created = await defaultBffClient.createContributor(householdId, payload);
      const contributors = await defaultBffClient.listContributors(householdId);
      this.contributors.set(contributors);
      this.succeed(`Added contributor "${created.displayAlias ?? payload.displayAlias}".`);
    }, 'We could not add the contributor. Please try again.');
  }

  async editContributor(contributor: Contributor): Promise<void> {
    const householdId = this.session.activeHouseholdId();
    if (!householdId) {
      this.fail('Select a household before editing a contributor.');
      return;
    }
    const payload = await this.openContributorDialog(contributor);
    if (!payload) return;
    await this.runAction(async () => {
      const updated = await defaultBffClient.updateContributor(contributor.id, payload);
      const contributors = await defaultBffClient.listContributors(householdId);
      this.contributors.set(contributors);
      this.succeed(`Updated contributor "${updated.displayAlias ?? payload.displayAlias}".`);
    }, 'We could not update the contributor. Please try again.');
  }

  async createInvitation(): Promise<void> {
    const householdId = this.session.activeHouseholdId();
    if (!householdId) {
      this.fail('Select a household before creating an invitation.');
      return;
    }
    const payload = await this.openInviteDialog();
    if (!payload) return;
    await this.runAction(async () => {
      const created = await defaultBffClient.createInvite(householdId, payload);
      const invites = await defaultBffClient.listInvites(householdId);
      this.invites.set(invites);
      this.succeed(
        `Created invitation for ${created.canonicalRelation ?? payload.canonicalRelation}.`,
      );
    }, 'We could not create the invitation. Please try again.');
  }

  async revokeInvitation(invite: Invite): Promise<void> {
    if (invite.status !== 'pending') return;
    const householdId = this.session.activeHouseholdId();
    if (!householdId) {
      this.fail('Select a household before revoking an invitation.');
      return;
    }
    await this.runAction(async () => {
      await defaultBffClient.updateInviteStatus(invite.id, 'revoked');
      const invites = await defaultBffClient.listInvites(householdId);
      this.invites.set(invites);
      this.succeed(`Revoked invitation for ${invite.canonicalRelation}.`);
    }, 'We could not revoke the invitation. Please try again.');
  }

  private async loadHouseholdDetails(householdId: string | null): Promise<void> {
    if (!householdId) {
      this.clearHouseholdDetails();
      return;
    }
    const [chronicles, contributors, invites] = await Promise.all([
      defaultBffClient.listChronicles(householdId),
      defaultBffClient.listContributors(householdId),
      defaultBffClient.listInvites(householdId),
    ]);
    if (householdId !== this.session.activeHouseholdId()) return;
    this.chronicles.set(chronicles);
    this.contributors.set(contributors);
    this.invites.set(invites);
    this.session.setChronicles(chronicles);
  }

  private clearHouseholdDetails(): void {
    this.chronicles.set([]);
    this.contributors.set([]);
    this.invites.set([]);
    this.session.setChronicles([]);
  }

  private async runAction(
    action: () => Promise<void>,
    fallback: string,
    requireIdle = true,
  ): Promise<void> {
    if (requireIdle && this.busy()) return;
    this.busy.set(true);
    this.statusMessage.set(null);
    try {
      await action();
    } catch (err) {
      this.fail(toUserFacingMessage(err, fallback));
    } finally {
      this.busy.set(false);
    }
  }

  private succeed(message: string): void {
    this.statusTone.set('success');
    this.statusMessage.set(message);
  }

  private fail(message: string): void {
    this.statusTone.set('error');
    this.statusMessage.set(message);
  }

  private async openHouseholdDialog(household?: Household): Promise<HouseholdFormPayload | null> {
    const ref = this.dialog.open<
      HouseholdFormDialogComponent,
      HouseholdDialogData,
      HouseholdFormPayload | null
    >(HouseholdFormDialogComponent, {
      data: { household },
      autoFocus: 'first-tabbable',
    });
    return (await firstValueFrom(ref.afterClosed())) ?? null;
  }

  private async openChronicleDialog(
    data: ChronicleDialogData,
  ): Promise<ChronicleFormPayload | null> {
    const ref = this.dialog.open<
      ChronicleFormDialogComponent,
      ChronicleDialogData,
      ChronicleFormPayload | null
    >(ChronicleFormDialogComponent, {
      data,
      autoFocus: 'first-tabbable',
    });
    return (await firstValueFrom(ref.afterClosed())) ?? null;
  }

  private async openContributorDialog(
    contributor?: Contributor,
  ): Promise<ContributorFormPayload | null> {
    const ref = this.dialog.open<
      ContributorFormDialogComponent,
      ContributorDialogData,
      ContributorFormPayload | null
    >(ContributorFormDialogComponent, {
      data: { contributor },
      autoFocus: 'first-tabbable',
    });
    return (await firstValueFrom(ref.afterClosed())) ?? null;
  }

  private async openInviteDialog(): Promise<InviteFormPayload | null> {
    const ref = this.dialog.open<InviteFormDialogComponent, unknown, InviteFormPayload | null>(
      InviteFormDialogComponent,
      { autoFocus: 'first-tabbable' },
    );
    return (await firstValueFrom(ref.afterClosed())) ?? null;
  }
}
