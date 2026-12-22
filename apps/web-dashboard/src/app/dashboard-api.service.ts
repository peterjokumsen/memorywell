import { Injectable } from '@angular/core';
import { defaultBffClient } from '@memorywell/ts-lib-api-client';
import type { ChildChronicle, Household, Memory, ReviewFlag } from '@memorywell/ts-lib-domain';

@Injectable({ providedIn: 'root' })
export class DashboardApiService {
  listHouseholds(): Promise<Household[]> {
    return defaultBffClient.listHouseholds();
  }

  createHousehold(name: string): Promise<Household> {
    return defaultBffClient.createHousehold(name);
  }

  listChronicles(householdId: string): Promise<ChildChronicle[]> {
    return defaultBffClient.listChronicles(householdId);
  }

  createChronicle(householdId: string, name: string): Promise<ChildChronicle> {
    return defaultBffClient.createChronicle(householdId, name);
  }

  listFlags(householdId: string): Promise<ReviewFlag[]> {
    return defaultBffClient.listFlags(householdId);
  }

  listMemories(chronicleId: string): Promise<Memory[]> {
    return defaultBffClient.listMemories(chronicleId);
  }

  listMemoriesByHousehold(
    householdId: string,
    options: { limit?: number; offset?: number; since?: string } = {},
  ): Promise<Memory[]> {
    return defaultBffClient.listMemoriesByHousehold(householdId, options);
  }

  updateMemoryPrivacy(id: string, isPrivate: boolean): Promise<Memory> {
    return defaultBffClient.updateMemoryPrivacy(id, isPrivate);
  }
}
