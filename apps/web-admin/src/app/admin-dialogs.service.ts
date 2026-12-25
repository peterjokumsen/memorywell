import { Injectable, inject } from '@angular/core';
import { MatDialog } from '@angular/material/dialog';
import type { Contributor, Household, Invite } from '@memorywell/ts-lib-domain';
import { openDialog } from '@memorywell/web-lib-ui';
import { AdminConfirmData, AdminConfirmDialogComponent } from './admin-confirm.dialog';
import {
  ChronicleDialogData,
  ChronicleFormDialogComponent,
  ChronicleFormPayload,
} from './chronicle-form.dialog';
import {
  ContributorDialogData,
  ContributorFormDialogComponent,
  ContributorFormPayload,
} from './contributor-form.dialog';
import {
  HouseholdDialogData,
  HouseholdFormDialogComponent,
  HouseholdFormPayload,
} from './household-form.dialog';
import { InviteFormDialogComponent, InviteFormPayload } from './invite-form.dialog';

@Injectable({ providedIn: 'root' })
export class AdminDialogsService {
  private readonly dialog = inject(MatDialog);

  openHouseholdDialog(household?: Household): Promise<HouseholdFormPayload | null> {
    return openDialog<HouseholdFormDialogComponent, HouseholdDialogData, HouseholdFormPayload>(
      this.dialog,
      HouseholdFormDialogComponent,
      { household },
    );
  }

  openChronicleDialog(data: ChronicleDialogData): Promise<ChronicleFormPayload | null> {
    return openDialog<ChronicleFormDialogComponent, ChronicleDialogData, ChronicleFormPayload>(
      this.dialog,
      ChronicleFormDialogComponent,
      data,
    );
  }

  openContributorDialog(
    contributor?: Contributor,
    chronicleId?: string,
  ): Promise<ContributorFormPayload | null> {
    const data: ContributorDialogData = { contributor };
    if (chronicleId) {
      data.chronicleId = chronicleId;
    }
    return openDialog<
      ContributorFormDialogComponent,
      ContributorDialogData,
      ContributorFormPayload
    >(this.dialog, ContributorFormDialogComponent, data);
  }

  openInviteDialog(): Promise<InviteFormPayload | null> {
    return openDialog<InviteFormDialogComponent, undefined, InviteFormPayload>(
      this.dialog,
      InviteFormDialogComponent,
    );
  }

  async confirmRevokeInvitation(invite: Invite): Promise<boolean> {
    const result = await openDialog<AdminConfirmDialogComponent, AdminConfirmData, boolean>(
      this.dialog,
      AdminConfirmDialogComponent,
      {
        title: 'Revoke this invitation?',
        message: `Revoking the invitation for ${invite.canonicalRelation} prevents its code from being claimed. This cannot be undone.`,
        confirmLabel: 'Revoke invitation',
      },
    );
    return result === true;
  }
}
