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
import {
  HouseholdOverviewService,
  type HouseholdOverview,
  type HouseholdOverviewTasks,
} from './household-overview.service';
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
    const authKey = this.authContextKey();
    try {
      const households = await this.api.listHouseholds();
      if (this.authContextKey() !== authKey) return;
      this.session.setHouseholds(households);
      const householdId = this.session.activeHouseholdId();
      if (householdId) {
        await this.loadHousehold(householdId);
      } else {
        this.loading.set(false);
      }
    } catch (err) {
      if (this.authContextKey() !== authKey) return;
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
    const contextKey = this.loadContextKey();
    this.loading.set(true);
    this.loadingActivity.set(true);
    this.loadError.set(null);
    this.activityError.set(null);
    this.feedback.set({ message: null, tone: 'info' });
    this.pendingReviews.set(0);
    this.allMemories.set([]);
    this.visibleCount.set(RECENT_PAGE_SIZE);
    const tasks = this.overviewTasks(householdId);
    const chroniclesTask = tasks.chronicles.then((chronicles) => {
      if (!this.isCurrentLoad(loadId, contextKey)) return;
      this.session.setChronicles(chronicles);
      this.loading.set(false);
    });
    const reviewsTask = tasks.pendingReviews.then((pendingReviews) => {
      if (!this.isCurrentLoad(loadId, contextKey)) return;
      this.pendingReviews.set(pendingReviews);
    });
    const memoriesTask = tasks.memories.then((result) => {
      if (!this.isCurrentLoad(loadId, contextKey)) return;
      this.allMemories.set(
        filterVisibleMemories(
          result.memories,
          this.auth.currentRole(),
          this.auth.principal()?.userId,
        ),
      );
      this.activityError.set(
        result.memoriesUnavailable ? 'We could not load recent activity. Please try again.' : null,
      );
      this.loadingActivity.set(false);
    });
    try {
      await Promise.all([chroniclesTask, reviewsTask, memoriesTask]);
      return this.isCurrentLoad(loadId, contextKey);
    } catch (err) {
      if (!this.isCurrentLoad(loadId, contextKey)) return false;
      this.activeLoadId += 1;
      this.session.setChronicles([]);
      this.allMemories.set([]);
      this.pendingReviews.set(0);
      const message = toUserFacingMessage(
        err,
        'We could not load this household. Please try again.',
      );
      this.loadError.set(message);
      this.fail(message);
      this.loading.set(false);
      this.loadingActivity.set(false);
      return false;
    } finally {
      if (this.isCurrentLoad(loadId, contextKey)) {
        this.loading.set(false);
        this.loadingActivity.set(false);
      }
    }
  }

  private overviewTasks(householdId: string): HouseholdOverviewTasks {
    if (typeof this.overview.start === 'function') {
      return this.overview.start(householdId, this.isOwner());
    }
    const legacy = this.overview.load(householdId, this.isOwner());
    return {
      chronicles: legacy.then((overview: HouseholdOverview) => overview.chronicles),
      pendingReviews: legacy.then((overview: HouseholdOverview) => overview.pendingReviews),
      memories: legacy.then((overview: HouseholdOverview) => ({
        memories: overview.memories,
        ...(overview.memoriesUnavailable ? { memoriesUnavailable: true } : {}),
      })),
    };
  }

  private authContextKey(): string {
    const principal = this.auth.principal();
    return [this.auth.state(), principal?.identityProvider ?? '', principal?.userId ?? ''].join(
      '|',
    );
  }

  private loadContextKey(): string {
    return `${this.authContextKey()}|${this.session.activeHouseholdId() ?? ''}`;
  }

  private isCurrentLoad(loadId: number, contextKey: string): boolean {
    return loadId === this.activeLoadId && contextKey === this.loadContextKey();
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
