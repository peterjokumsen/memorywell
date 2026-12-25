import { TestBed } from '@angular/core/testing';
import { MatDialog } from '@angular/material/dialog';
import { of } from 'rxjs';
import { vi } from 'vitest';
import { AdminConfirmDialogComponent } from './admin-confirm.dialog';
import { AdminDialogsService } from './admin-dialogs.service';
import { ChronicleFormDialogComponent } from './chronicle-form.dialog';
import { ContributorFormDialogComponent } from './contributor-form.dialog';
import { HouseholdFormDialogComponent } from './household-form.dialog';
import { InviteFormDialogComponent } from './invite-form.dialog';

describe('AdminDialogsService', () => {
  let service: AdminDialogsService;
  let open: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    open = vi.fn().mockReturnValue({ afterClosed: () => of({ name: 'Result' }) });
    TestBed.configureTestingModule({
      providers: [{ provide: MatDialog, useValue: { open } }],
    });
    service = TestBed.inject(AdminDialogsService);
  });

  it('opens the household dialog with the household data', async () => {
    await expect(service.openHouseholdDialog()).resolves.toEqual({ name: 'Result' });
    expect(open).toHaveBeenCalledWith(HouseholdFormDialogComponent, {
      autoFocus: 'first-tabbable',
      data: { household: undefined },
    });
  });

  it('opens the chronicle dialog with the provided context', async () => {
    await service.openChronicleDialog({ householdName: 'Home' });
    expect(open).toHaveBeenCalledWith(ChronicleFormDialogComponent, {
      autoFocus: 'first-tabbable',
      data: { householdName: 'Home' },
    });
  });

  it('opens the contributor dialog with optional contributor data', async () => {
    await service.openContributorDialog();
    expect(open).toHaveBeenCalledWith(ContributorFormDialogComponent, {
      autoFocus: 'first-tabbable',
      data: { contributor: undefined },
    });
  });

  it('opens the invite dialog and returns null when canceled', async () => {
    open.mockReturnValue({ afterClosed: () => of(null) });

    await expect(service.openInviteDialog()).resolves.toBeNull();
    expect(open).toHaveBeenCalledWith(InviteFormDialogComponent, {
      autoFocus: 'first-tabbable',
      data: undefined,
    });
  });

  it('opens the revoke confirmation with the invitation context', async () => {
    open.mockReturnValue({ afterClosed: () => of(true) });
    const invite = {
      id: 'i1',
      householdId: 'h1',
      role: 'Full Contributor',
      canonicalRelation: 'Cousin',
      status: 'pending',
    } as const;

    await expect(service.confirmRevokeInvitation(invite)).resolves.toBe(true);
    expect(open).toHaveBeenCalledWith(
      AdminConfirmDialogComponent,
      expect.objectContaining({
        autoFocus: 'first-tabbable',
        data: expect.objectContaining({
          title: 'Revoke this invitation?',
          confirmLabel: 'Revoke invitation',
        }),
      }),
    );
    open.mockReturnValue({ afterClosed: () => of(null) });
    await expect(service.confirmRevokeInvitation(invite)).resolves.toBe(false);
  });
});
