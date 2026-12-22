import { Injectable, inject } from '@angular/core';
import type { ChildChronicle, Memory } from '@memorywell/ts-lib-domain';
import { DashboardApiService } from './dashboard-api.service';

export interface HouseholdOverview {
  chronicles: ChildChronicle[];
  pendingReviews: number;
  memories: Memory[];
  memoriesUnavailable?: boolean;
}

@Injectable({ providedIn: 'root' })
export class HouseholdOverviewService {
  private readonly api = inject(DashboardApiService);

  async load(householdId: string, isOwner: boolean): Promise<HouseholdOverview> {
    const chronicles = await this.api.listChronicles(householdId);
    const pendingReviews = isOwner
      ? (await this.api.listFlags(householdId)).filter((flag) => flag.status === 'pending').length
      : 0;
    try {
      const memories = await this.api.listMemoriesByHousehold(householdId, { limit: 20 });
      return { chronicles, pendingReviews, memories };
    } catch {
      return { chronicles, pendingReviews, memories: [], memoriesUnavailable: true };
    }
  }
}
