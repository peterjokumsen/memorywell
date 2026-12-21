import { Injectable, inject } from '@angular/core';
import type { ChildChronicle, Memory } from '@memorywell/ts-lib-domain';
import { DashboardApiService } from './dashboard-api.service';

export interface HouseholdOverview {
  chronicles: ChildChronicle[];
  pendingReviews: number;
  memories: Memory[];
}

@Injectable({ providedIn: 'root' })
export class HouseholdOverviewService {
  private readonly api = inject(DashboardApiService);

  async load(householdId: string, isOwner: boolean): Promise<HouseholdOverview> {
    const chronicles = await this.api.listChronicles(householdId);
    const pendingReviews = isOwner
      ? (await this.api.listFlags(householdId)).filter((flag) => flag.status === 'pending').length
      : 0;
    const memoryArrays = await Promise.all(
      chronicles.map((chronicle) =>
        this.api.listMemories(chronicle.id).catch(() => [] as Memory[]),
      ),
    );
    return { chronicles, pendingReviews, memories: memoryArrays.flat() };
  }
}
