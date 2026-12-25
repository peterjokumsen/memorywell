import { computed, inject, Injectable, signal } from '@angular/core';
import { MatDialog } from '@angular/material/dialog';
import { toUserFacingMessage } from '@memorywell/ts-lib-api-client';
import {
  canContribute as canContributeRole,
  filterVisibleMemories,
  type Memory,
} from '@memorywell/ts-lib-domain';
import { AuthService, SessionContextService } from '@memorywell/web-lib-auth';
import { openDialog, type FeedbackState } from '@memorywell/web-lib-ui';
import { DashboardApiService } from './dashboard-api.service';
import {
  CreateEntityDialogComponent,
  type CreateEntityDialogData,
} from './dashboard-create.dialog';
import { HouseholdOverviewService } from './household-overview.service';
import { hasMoreMemories, RECENT_PAGE_SIZE, selectRecentMemories } from './recent-memories';

@Injectable()
export class DashboardStore {
  private readonly api = inject(DashboardApiService);
  private readonly overview = inject(HouseholdOverviewService);
  private readonly dialog = inject(MatDialog);
  private readonly session = inject(SessionContextService);
  private readonly auth = inject(AuthService);
  private readonly allMemories = signal<Memory[]>([]);
  private readonly visibleCount = signal(RECENT_PAGE_SIZE);

  readonly households = this.session.households;
  readonly chronicles = this.session.chronicles;
  readonly activeHousehold = this.session.activeHousehold;
  readonly activeHouseholdId = this.session.activeHouseholdId;
  readonly isOwner = this.auth.isOwner;
  readonly loading = signal(false);
  readonly loadError = signal<string | null>(null);
  readonly activityError = signal<string | null>(null);
  readonly busy = signal(false);
  readonly feedback = signal<FeedbackState>({ message: null, tone: 'info' });
  readonly pendingReviews = signal(0);
  readonly loadingActivity = signal(false);
  readonly canContribute = computed(() => canContributeRole(this.auth.currentRole()));
  readonly canManagePrivacy = this.auth.isOwner;
  readonly recentMemories = computed(() =>
    selectRecentMemories(this.allMemories(), this.visibleCount()),
  );
  readonly hasMore = computed(() => hasMoreMemories(this.allMemories(), this.visibleCount()));

  private activeLoadId = 0;

  async init(): Promise<void> {
    this.loading.set(true);
    this.loadError.set(null);
    this.activityError.set(null);
    this.feedback.set({ message: null, tone: 'info' });
    try {
      const households = await this.api.listHouseholds();
      this.session.setHouseholds(households);
      const householdId = this.session.activeHouseholdId();
      if (householdId) {
        await this.loadHousehold(householdId);
      }
    } catch (err) {
      const message = toUserFacingMessage(
        err,
        'We could not load your dashboard. Please try again.',
      );
      this.loadError.set(message);
      this.fail(message);
    } finally {
      this.loading.set(false);
    }
  }

  async onHouseholdChange(householdId: string): Promise<void> {
    if (this.busy()) return;
    this.session.selectHousehold(householdId);
    await this.loadHousehold(householdId);
  }

  async loadHousehold(householdId: string): Promise<boolean> {
    const loadId = ++this.activeLoadId;
    this.loading.set(true);
    this.loadingActivity.set(true);
    this.loadError.set(null);
    this.activityError.set(null);
    this.feedback.set({ message: null, tone: 'info' });
    this.allMemories.set([]);
    this.visibleCount.set(RECENT_PAGE_SIZE);
    try {
      const overview = await this.overview.load(householdId, this.isOwner());
      if (loadId !== this.activeLoadId) return false;
      this.session.setChronicles(overview.chronicles);
      this.pendingReviews.set(overview.pendingReviews);
      this.allMemories.set(
        filterVisibleMemories(
          overview.memories,
          this.auth.currentRole(),
          this.auth.principal()?.userId,
        ),
      );
      this.activityError.set(
        overview.memoriesUnavailable
          ? 'We could not load recent activity. Please try again.'
          : null,
      );
      return true;
    } catch (err) {
      if (loadId !== this.activeLoadId) return false;
      const message = toUserFacingMessage(
        err,
        'We could not load this household. Please try again.',
      );
      this.loadError.set(message);
      this.fail(message);
      return false;
    } finally {
      if (loadId === this.activeLoadId) {
        this.loading.set(false);
        this.loadingActivity.set(false);
      }
    }
  }

  async createHousehold(): Promise<void> {
    if (!this.auth.isOwner()) {
      this.fail('Only household owners can create a household.');
      return;
    }
    if (this.busy()) return;
    const name = await this.promptForName({
      title: 'New household',
      fieldLabel: 'Household name',
      submitLabel: 'Create household',
    });
    if (!name) return;
    this.busy.set(true);
    this.feedback.set({ message: null, tone: 'info' });
    try {
      const created = await this.api.createHousehold(name);
      const households = await this.api.listHouseholds();
      this.session.setHouseholds(households);
      this.session.selectHousehold(created.id);
      this.session.selectChronicle(null);
      const loaded = await this.loadHousehold(created.id);
      if (loaded) {
        this.succeed(`Created household "${created.name}".`);
      }
    } catch (err) {
      this.fail(toUserFacingMessage(err, 'We could not create the household. Please try again.'));
    } finally {
      this.busy.set(false);
    }
  }

  async createChronicle(): Promise<void> {
    if (!this.auth.isOwner()) {
      this.fail('Only household owners can create a chronicle.');
      return;
    }
    if (this.busy()) return;
    const householdId = this.session.activeHouseholdId();
    if (!householdId) {
      this.fail('Select or create a household before adding a chronicle.');
      return;
    }
    const household = this.session.activeHousehold();
    const name = await this.promptForName({
      title: household ? `New chronicle for ${household.name}` : 'New chronicle',
      fieldLabel: 'Chronicle name',
      submitLabel: 'Create chronicle',
    });
    if (!name) return;
    this.busy.set(true);
    this.feedback.set({ message: null, tone: 'info' });
    try {
      const created = await this.api.createChronicle(householdId, name);
      const chronicles = await this.api.listChronicles(householdId);
      this.session.setChronicles(chronicles);
      this.session.selectChronicle(created.id);
      this.succeed(`Created chronicle "${created.name}".`);
    } catch (err) {
      this.fail(toUserFacingMessage(err, 'We could not create the chronicle. Please try again.'));
    } finally {
      this.busy.set(false);
    }
  }

  selectChronicle(chronicleId: string): void {
    this.session.selectChronicle(chronicleId);
  }

  showMore(): void {
    this.visibleCount.update((count) => count + RECENT_PAGE_SIZE);
  }

  async toggleMemoryPrivacy(memory: Memory): Promise<void> {
    if (!this.auth.isOwner()) return;
    const next = !(memory.isPrivate ?? false);
    try {
      const updated = await this.api.updateMemoryPrivacy(memory.id, next);
      this.allMemories.update((items) =>
        items.map((item) => (item.id === memory.id ? { ...item, ...updated } : item)),
      );
      this.succeed(updated.isPrivate ? 'Memory marked private.' : 'Memory made public.');
    } catch (err) {
      this.fail(toUserFacingMessage(err, 'We could not update this memory. Please try again.'));
    }
  }

  async reloadActivity(): Promise<void> {
    const householdId = this.session.activeHouseholdId();
    if (householdId) {
      await this.loadHousehold(householdId);
    }
  }

  async refreshSession(): Promise<void> {
    if (this.loading()) return;
    await this.auth.loadSession();
    if (this.auth.state() === 'ready') {
      await this.init();
    }
  }

  private async promptForName(data: CreateEntityDialogData): Promise<string | null> {
    return openDialog<CreateEntityDialogComponent, CreateEntityDialogData, string>(
      this.dialog,
      CreateEntityDialogComponent,
      data,
    );
  }

  private succeed(message: string): void {
    this.feedback.set({ message, tone: 'success' });
  }

  private fail(message: string): void {
    this.feedback.set({ message, tone: 'error' });
  }
}
