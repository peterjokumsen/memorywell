import { Injectable, computed, effect, inject, signal, untracked } from '@angular/core';
import { AuthService, ReviewFlagsService, SessionContextService } from '@memorywell/web-lib-auth';

/**
 * Loads the pending review count only for an authorized Owner in the active
 * household. Non-owners never issue a flags request or see a count. Requests
 * share the identity/household cache with the dashboard and refresh after
 * review mutations invalidate it.
 */
@Injectable({ providedIn: 'root' })
export class ReviewBadgeService {
  private readonly auth = inject(AuthService);
  private readonly session = inject(SessionContextService);
  private readonly reviewFlags = inject(ReviewFlagsService);
  private readonly count = signal(0);
  private requestSequence = 0;

  readonly pendingCount = computed(() =>
    this.auth.state() === 'ready' && this.auth.isOwner() ? this.count() : 0,
  );

  constructor() {
    effect(() => {
      const state = this.auth.state();
      const owner = this.auth.isOwner();
      const householdId = this.session.activeHouseholdId();
      this.reviewFlags.invalidationVersion();
      untracked(() => {
        void this.refreshForContext(state, owner, householdId);
      });
    });
  }

  async refresh(
    state = this.auth.state(),
    owner = this.auth.isOwner(),
    householdId = this.session.activeHouseholdId(),
  ): Promise<void> {
    return this.loadCount(state, owner, householdId, true);
  }

  private async refreshForContext(
    state: ReturnType<AuthService['state']>,
    owner: boolean,
    householdId: string | null,
  ): Promise<void> {
    return this.loadCount(state, owner, householdId, false);
  }

  private async loadCount(
    state: ReturnType<AuthService['state']>,
    owner: boolean,
    householdId: string | null,
    force: boolean,
  ): Promise<void> {
    const sequence = ++this.requestSequence;
    if (state !== 'ready' || !owner || !householdId) {
      this.count.set(0);
      return;
    }
    try {
      const count = await this.reviewFlags.pendingCountFor(householdId, { force });
      if (!this.isCurrent(sequence, state, owner, householdId)) return;
      this.count.set(count);
    } catch {
      if (this.isCurrent(sequence, state, owner, householdId)) {
        this.count.set(0);
      }
    }
  }

  private isCurrent(
    sequence: number,
    state: ReturnType<AuthService['state']>,
    owner: boolean,
    householdId: string | null,
  ): boolean {
    return (
      sequence === this.requestSequence &&
      state === this.auth.state() &&
      owner === this.auth.isOwner() &&
      householdId === this.session.activeHouseholdId()
    );
  }
}
