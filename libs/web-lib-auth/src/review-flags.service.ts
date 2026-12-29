import { Injectable, inject, signal } from '@angular/core';
import { defaultBffClient } from '@memorywell/ts-lib-api-client';
import { AuthService } from './auth.service';

interface ReviewCountEntry {
  householdId: string;
  promise: Promise<number>;
  settled: boolean;
}

/**
 * Request-scoped-style shared cache for owner pending-review counts. Concurrent
 * shell badge and dashboard requests for the same identity and household share
 * one flags request; entries are cleared on mutation invalidation.
 */
@Injectable({ providedIn: 'root' })
export class ReviewFlagsService {
  private readonly auth = inject(AuthService);
  private readonly entries = new Map<string, ReviewCountEntry>();
  private readonly invalidationVersionSignal = signal(0);

  readonly invalidationVersion = this.invalidationVersionSignal.asReadonly();

  async pendingCountFor(
    householdId: string | null | undefined,
    options: { force?: boolean } = {},
  ): Promise<number> {
    if (!householdId || this.auth.state() !== 'ready' || !this.auth.isOwner()) {
      return 0;
    }
    const identity = this.identityKey();
    if (!identity) return 0;
    const key = `${identity}\u001f${householdId}`;
    const existing = this.entries.get(key);
    if (existing && (!options.force || !existing.settled)) {
      return existing.promise;
    }
    const entry: ReviewCountEntry = {
      householdId,
      promise: this.fetchCount(householdId),
      settled: false,
    };
    this.entries.set(key, entry);
    try {
      const count = await entry.promise;
      if (this.entries.get(key) === entry) {
        entry.settled = true;
      }
      return count;
    } catch (error) {
      if (this.entries.get(key) === entry) {
        this.entries.delete(key);
      }
      throw error;
    }
  }

  invalidate(householdId?: string | null): void {
    if (householdId === undefined || householdId === null) {
      this.entries.clear();
    } else {
      for (const [key, entry] of this.entries) {
        if (entry.householdId === householdId) {
          this.entries.delete(key);
        }
      }
    }
    this.invalidationVersionSignal.update((version) => version + 1);
  }

  private identityKey(): string | null {
    const principal = this.auth.principal();
    if (!principal) return null;
    return `${principal.identityProvider}\u001f${principal.userId}`;
  }

  private fetchCount(householdId: string): Promise<number> {
    return defaultBffClient
      .listFlags(householdId)
      .then((flags) => flags.filter((flag) => flag.status === 'pending').length);
  }
}
