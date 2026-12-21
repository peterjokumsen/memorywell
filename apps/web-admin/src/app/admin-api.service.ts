import { Injectable } from '@angular/core';
import { defaultBffClient } from '@memorywell/ts-lib-api-client';
import type { ChildChronicle, Contributor, Household, Invite } from '@memorywell/ts-lib-domain';
import { toChronicleCreateDetails, toChronicleUpdatePayload } from './admin-payload-mappers';
import type { ChronicleFormPayload } from './chronicle-form.dialog';
import type { ContributorFormPayload } from './contributor-form.dialog';
import type { InviteFormPayload } from './invite-form.dialog';

@Injectable({ providedIn: 'root' })
export class AdminApiService {
  listHouseholds(): Promise<Household[]> {
    return defaultBffClient.listHouseholds();
  }

  createHousehold(name: string): Promise<Household> {
    return defaultBffClient.createHousehold(name);
  }

  updateHousehold(id: string, name: string): Promise<Household> {
    return defaultBffClient.updateHousehold(id, { name });
  }

  listChronicles(householdId: string): Promise<ChildChronicle[]> {
    return defaultBffClient.listChronicles(householdId);
  }

  createChronicle(householdId: string, payload: ChronicleFormPayload): Promise<ChildChronicle> {
    return defaultBffClient.createChronicle(
      householdId,
      payload.name,
      toChronicleCreateDetails(payload),
    );
  }

  updateChronicle(id: string, payload: ChronicleFormPayload): Promise<ChildChronicle> {
    return defaultBffClient.updateChronicle(id, toChronicleUpdatePayload(payload));
  }

  listContributors(householdId: string): Promise<Contributor[]> {
    return defaultBffClient.listContributors(householdId);
  }

  createContributor(householdId: string, payload: ContributorFormPayload): Promise<Contributor> {
    return defaultBffClient.createContributor(householdId, payload);
  }

  updateContributor(id: string, payload: ContributorFormPayload): Promise<Contributor> {
    return defaultBffClient.updateContributor(id, payload);
  }

  listInvites(householdId: string): Promise<Invite[]> {
    return defaultBffClient.listInvites(householdId);
  }

  createInvite(householdId: string, payload: InviteFormPayload): Promise<Invite> {
    return defaultBffClient.createInvite(householdId, payload);
  }

  updateInviteStatus(id: string, status: Invite['status']): Promise<Invite> {
    return defaultBffClient.updateInviteStatus(id, status);
  }
}
