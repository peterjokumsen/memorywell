import { Injectable, inject } from '@angular/core';
import type { ChildChronicle, Memory } from '@memorywell/ts-lib-domain';
import { ReviewFlagsService } from '@memorywell/web-lib-auth';
import { DashboardApiService } from './dashboard-api.service';

export interface HouseholdOverview {
  chronicles: ChildChronicle[];
  pendingReviews: number;
  memories: Memory[];
  memoriesUnavailable?: boolean;
}

export interface HouseholdOverviewMemories {
  memories: Memory[];
  memoriesUnavailable?: boolean;
}

export interface HouseholdOverviewTasks {
  chronicles: Promise<ChildChronicle[]>;
  pendingReviews: Promise<number>;
  memories: Promise<HouseholdOverviewMemories>;
}

@Injectable({ providedIn: 'root' })
export class HouseholdOverviewService {
  private readonly api = inject(DashboardApiService);
  private readonly reviewFlags = inject(ReviewFlagsService);

  /**
   * Starts the independent authorized dashboard requests together so the
   * store can render chronicles, pending reviews and activity progressively.
   */
  start(householdId: string, isOwner: boolean): HouseholdOverviewTasks {
    const chronicles = this.api.listChronicles(householdId);
    const pendingReviews = isOwner
      ? this.reviewFlags.pendingCountFor(householdId)
      : Promise.resolve(0);
    const memories = this.api.listMemoriesByHousehold(householdId, { limit: 20 }).then(
      (items): HouseholdOverviewMemories => ({ memories: items }),
      (): HouseholdOverviewMemories => ({ memories: [], memoriesUnavailable: true }),
    );
    return { chronicles, pendingReviews, memories };
  }

  async load(householdId: string, isOwner: boolean): Promise<HouseholdOverview> {
    const tasks = this.start(householdId, isOwner);
    const [chronicles, pendingReviews, memoriesResult] = await Promise.all([
      tasks.chronicles,
      tasks.pendingReviews,
      tasks.memories,
    ]);
    return {
      chronicles,
      pendingReviews,
      memories: memoriesResult.memories,
      ...(memoriesResult.memoriesUnavailable ? { memoriesUnavailable: true } : {}),
    };
  }
}
