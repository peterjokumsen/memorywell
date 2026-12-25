import { Injectable, inject, signal } from '@angular/core';
import { toUserFacingMessage } from '@memorywell/ts-lib-api-client';
import type { ChildChronicle, Contributor, Household, Invite } from '@memorywell/ts-lib-domain';
import { displayAliasLabel } from '@memorywell/ts-lib-domain';
import { SessionContextService } from '@memorywell/web-lib-auth';
import type { FeedbackState } from '@memorywell/web-lib-ui';
import { AdminApiService } from './admin-api.service';
import { AdminDialogsService } from './admin-dialogs.service';

@Injectable()
export class AdminStore {
  private readonly api = inject(AdminApiService);
  private readonly dialogs = inject(AdminDialogsService);
  private readonly session = inject(SessionContextService);

  readonly households = this.session.households;
  readonly activeHousehold = this.session.activeHousehold;
  readonly activeHouseholdId = this.session.activeHouseholdId;
  readonly activeChronicleId = this.session.activeChronicleId;
  readonly chronicles = signal<ChildChronicle[]>([]);
  readonly contributors = signal<Contributor[]>([]);
  readonly invites = signal<Invite[]>([]);
  readonly loading = signal(false);
  readonly loadError = signal<string | null>(null);
  readonly busy = signal(false);
  readonly feedback = signal<FeedbackState>({ message: null, tone: 'info' });

  private activeLoadId = 0;

  async init(): Promise<void> {
    this.loading.set(true);
    this.loadError.set(null);
    try {
      const households = await this.api.listHouseholds();
      this.session.setHouseholds(households);
      await this.loadHousehold(this.session.activeHouseholdId());
    } catch (err) {
      const message = toUserFacingMessage(
        err,
        'We could not load administration. Please try again.',
      );
      this.loadError.set(message);
      this.fail(message);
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
      () => this.loadHousehold(householdId),
      'We could not load this household. Please try again.',
    );
  }

  async loadHousehold(householdId: string | null): Promise<void> {
    const loadId = ++this.activeLoadId;
    if (!householdId) {
      this.clearHouseholdDetails();
      return;
    }
    const [chronicles, contributors, invites] = await Promise.all([
      this.api.listChronicles(householdId),
      this.api.listContributors(householdId),
      this.api.listInvites(householdId),
    ]);
    if (loadId !== this.activeLoadId || householdId !== this.session.activeHouseholdId()) return;
    this.chronicles.set(chronicles);
    this.contributors.set(contributors);
    this.invites.set(invites);
    this.session.setChronicles(chronicles);
  }

  async createHousehold(): Promise<void> {
    if (this.busy()) return;
    const payload = await this.dialogs.openHouseholdDialog();
    if (!payload) return;
    await this.runAction(async () => {
      const created = await this.api.createHousehold(payload.name);
      await this.refreshHouseholds();
      this.session.selectHousehold(created.id);
      this.session.selectChronicle(null);
      this.clearHouseholdDetails();
      await this.loadHousehold(created.id);
      this.succeed(`Created household "${created.name}".`);
    }, 'We could not create the household. Please try again.');
  }

  async editHousehold(household: Household): Promise<void> {
    if (this.busy()) return;
    const payload = await this.dialogs.openHouseholdDialog(household);
    if (!payload) return;
    await this.runAction(async () => {
      const updated = await this.api.updateHousehold(household.id, payload.name);
      await this.refreshHouseholds();
      this.succeed(`Updated household "${updated.name}".`);
    }, 'We could not update the household. Please try again.');
  }

  async createChronicle(): Promise<void> {
    if (this.busy()) return;
    const householdId = this.session.activeHouseholdId();
    if (!householdId) {
      this.fail('Select a household before creating a chronicle.');
      return;
    }
    const payload = await this.dialogs.openChronicleDialog({
      householdName: this.session.activeHousehold()?.name,
    });
    if (!payload) return;
    await this.runAction(async () => {
      const created = await this.api.createChronicle(householdId, payload);
      await this.refreshChronicles(householdId);
      this.session.selectChronicle(created.id);
      this.succeed(`Created chronicle "${created.name}".`);
    }, 'We could not create the chronicle. Please try again.');
  }

  async editChronicle(chronicle: ChildChronicle): Promise<void> {
    if (this.busy()) return;
    const householdId = this.session.activeHouseholdId();
    if (!householdId) {
      this.fail('Select a household before editing a chronicle.');
      return;
    }
    const payload = await this.dialogs.openChronicleDialog({ chronicle });
    if (!payload) return;
    await this.runAction(async () => {
      const updated = await this.api.updateChronicle(chronicle.id, payload);
      await this.refreshChronicles(householdId);
      this.succeed(`Updated chronicle "${updated.name}".`);
    }, 'We could not update the chronicle. Please try again.');
  }

  async createContributor(): Promise<void> {
    if (this.busy()) return;
    const householdId = this.session.activeHouseholdId();
    if (!householdId) {
      this.fail('Select a household before adding a contributor.');
      return;
    }
    const chronicleId = this.activeChronicleId() ?? undefined;
    const payload = await this.dialogs.openContributorDialog(undefined, chronicleId);
    if (!payload) return;
    await this.runAction(async () => {
      const created = await this.api.createContributor(householdId, payload);
      await this.refreshContributors(householdId);
      const label =
        displayAliasLabel(created.displayAlias, chronicleId) ||
        displayAliasLabel(payload.displayAlias, chronicleId);
      this.succeed(`Added contributor "${label}".`);
    }, 'We could not add the contributor. Please try again.');
  }

  async editContributor(contributor: Contributor): Promise<void> {
    if (this.busy()) return;
    const householdId = this.session.activeHouseholdId();
    if (!householdId) {
      this.fail('Select a household before editing a contributor.');
      return;
    }
    const chronicleId = this.activeChronicleId() ?? undefined;
    const payload = await this.dialogs.openContributorDialog(contributor, chronicleId);
    if (!payload) return;
    await this.runAction(async () => {
      const updated = await this.api.updateContributor(contributor.id, payload);
      await this.refreshContributors(householdId);
      const label =
        displayAliasLabel(updated.displayAlias, chronicleId) ||
        displayAliasLabel(payload.displayAlias, chronicleId);
      this.succeed(`Updated contributor "${label}".`);
    }, 'We could not update the contributor. Please try again.');
  }

  async createInvitation(): Promise<void> {
    if (this.busy()) return;
    const householdId = this.session.activeHouseholdId();
    if (!householdId) {
      this.fail('Select a household before creating an invitation.');
      return;
    }
    const payload = await this.dialogs.openInviteDialog();
    if (!payload) return;
    await this.runAction(async () => {
      const created = await this.api.createInvite(householdId, payload);
      await this.refreshInvites(householdId);
      this.succeed(
        `Created invitation for ${created.canonicalRelation ?? payload.canonicalRelation}.`,
      );
    }, 'We could not create the invitation. Please try again.');
  }

  async revokeInvitation(invite: Invite): Promise<void> {
    if (this.busy() || invite.status !== 'pending') return;
    const householdId = this.session.activeHouseholdId();
    if (!householdId) {
      this.fail('Select a household before revoking an invitation.');
      return;
    }
    const confirmed = await this.dialogs.confirmRevokeInvitation(invite);
    if (!confirmed) return;
    await this.runAction(async () => {
      await this.api.updateInviteStatus(invite.id, 'revoked');
      await this.refreshInvites(householdId);
      this.succeed(`Revoked invitation for ${invite.canonicalRelation}.`);
    }, 'We could not revoke the invitation. Please try again.');
  }

  private async refreshHouseholds(): Promise<void> {
    this.session.setHouseholds(await this.api.listHouseholds());
  }

  private async refreshChronicles(householdId: string): Promise<void> {
    const chronicles = await this.api.listChronicles(householdId);
    this.chronicles.set(chronicles);
    this.session.setChronicles(chronicles);
  }

  private async refreshContributors(householdId: string): Promise<void> {
    this.contributors.set(await this.api.listContributors(householdId));
  }

  private async refreshInvites(householdId: string): Promise<void> {
    this.invites.set(await this.api.listInvites(householdId));
  }

  private clearHouseholdDetails(): void {
    this.chronicles.set([]);
    this.contributors.set([]);
    this.invites.set([]);
    this.session.setChronicles([]);
  }

  private async runAction(action: () => Promise<void>, fallback: string): Promise<void> {
    if (this.busy()) return;
    this.busy.set(true);
    this.feedback.set({ message: null, tone: 'info' });
    try {
      await action();
    } catch (err) {
      this.fail(toUserFacingMessage(err, fallback));
    } finally {
      this.busy.set(false);
    }
  }

  private succeed(message: string): void {
    this.feedback.set({ message, tone: 'success' });
  }

  private fail(message: string): void {
    this.feedback.set({ message, tone: 'error' });
  }
}
