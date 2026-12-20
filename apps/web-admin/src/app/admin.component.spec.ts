import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MatDialog } from '@angular/material/dialog';
import {
  ApiError,
  defaultBffClient,
  friendlyMessageForStatus,
} from '@memorywell/ts-lib-api-client';
import type { ChildChronicle, Contributor, Household, Invite } from '@memorywell/ts-lib-domain';
import { SessionContextService } from '@memorywell/web-lib-auth';
import { of } from 'rxjs';
import { vi } from 'vitest';
import { AdminComponent } from './admin.component';

describe('AdminComponent', () => {
  let fixture: ComponentFixture<AdminComponent>;
  let component: AdminComponent;
  let dialog: MatDialog;
  let session: SessionContextService;

  const household = { id: 'h1', name: 'Home' } as Household;
  const household2 = { id: 'h2', name: 'Second Home' } as Household;
  const chronicle = {
    id: 'c1',
    householdId: 'h1',
    name: 'Mila',
    age: '3 years',
    avatar: '',
    memoryCount: 2,
    lastActivity: '',
  } as ChildChronicle;
  const contributor = {
    id: 'p1',
    householdId: 'h1',
    name: 'June Hansen',
    canonicalRelation: 'Grandmother',
    displayAlias: 'Grandma June',
    role: 'Owner',
    cadence: 'monthly',
  } as Contributor;
  const invite = {
    id: 'i1',
    householdId: 'h1',
    role: 'Full Contributor',
    canonicalRelation: 'Cousin',
    status: 'pending',
    expiresAt: '2027-01-01',
  } as Invite;

  function mockClient(
    overrides: Partial<{
      households: Household[];
      chronicles: ChildChronicle[];
      contributors: Contributor[];
      invites: Invite[];
    }> = {},
  ): void {
    vi.spyOn(defaultBffClient, 'listHouseholds').mockResolvedValue(
      overrides.households ?? [household],
    );
    vi.spyOn(defaultBffClient, 'listChronicles').mockResolvedValue(
      overrides.chronicles ?? [chronicle],
    );
    vi.spyOn(defaultBffClient, 'listContributors').mockResolvedValue(
      overrides.contributors ?? [contributor],
    );
    vi.spyOn(defaultBffClient, 'listInvites').mockResolvedValue(overrides.invites ?? [invite]);
  }

  function mockDialogResult(result: unknown): void {
    vi.spyOn(dialog, 'open').mockReturnValue({
      afterClosed: () => of(result),
    } as unknown as ReturnType<MatDialog['open']>);
  }

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [AdminComponent],
    }).compileComponents();
    fixture = TestBed.createComponent(AdminComponent);
    component = fixture.componentInstance;
    dialog = TestBed.inject(MatDialog);
    session = TestBed.inject(SessionContextService);
    session.setHouseholds([]);
    session.setChronicles([]);
    session.selectHousehold(null);
    session.selectChronicle(null);
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('loads households and the active household details on init', async () => {
    mockClient();
    await component.ngOnInit();

    expect(defaultBffClient.listHouseholds).toHaveBeenCalled();
    expect(defaultBffClient.listChronicles).toHaveBeenCalledWith('h1');
    expect(defaultBffClient.listContributors).toHaveBeenCalledWith('h1');
    expect(defaultBffClient.listInvites).toHaveBeenCalledWith('h1');
    expect(session.households()).toEqual([household]);
    expect(component.chronicles()).toEqual([chronicle]);
    expect(component.contributors()).toEqual([contributor]);
    expect(component.invites()).toEqual([invite]);
    expect(component.loading()).toBe(false);
  });

  it('selects another household and reloads its scoped details', async () => {
    mockClient({ households: [household, household2] });
    session.setHouseholds([household, household2]);
    await component.selectHousehold('h2');

    expect(session.activeHouseholdId()).toBe('h2');
    expect(defaultBffClient.listChronicles).toHaveBeenCalledWith('h2');
    expect(defaultBffClient.listContributors).toHaveBeenCalledWith('h2');
    expect(defaultBffClient.listInvites).toHaveBeenCalledWith('h2');
  });

  it('creates a household, refreshes the list, and makes it active', async () => {
    mockClient({ households: [household, household2] });
    vi.spyOn(defaultBffClient, 'createHousehold').mockResolvedValue(household2);
    mockDialogResult({ name: 'Second Home' });

    await component.createHousehold();

    expect(defaultBffClient.createHousehold).toHaveBeenCalledWith('Second Home');
    expect(session.activeHouseholdId()).toBe('h2');
    expect(defaultBffClient.listChronicles).toHaveBeenCalledWith('h2');
    expect(component.statusTone()).toBe('success');
    expect(component.statusMessage()).toContain('Second Home');
  });

  it('edits a household and refreshes the list from the BFF', async () => {
    const renamed = { ...household, name: 'Renamed Home' };
    mockClient({ households: [renamed] });
    vi.spyOn(defaultBffClient, 'updateHousehold').mockResolvedValue(renamed);
    mockDialogResult({ name: 'Renamed Home' });

    await component.editHousehold(household);

    expect(defaultBffClient.updateHousehold).toHaveBeenCalledWith('h1', { name: 'Renamed Home' });
    expect(session.households()[0].name).toBe('Renamed Home');
    expect(component.statusTone()).toBe('success');
  });

  it('reports an error when creating a chronicle without an active household', async () => {
    const openSpy = vi.spyOn(dialog, 'open');
    await component.createChronicle();
    expect(component.statusTone()).toBe('error');
    expect(openSpy).not.toHaveBeenCalled();
  });

  it('creates a chronicle for the active household and activates it', async () => {
    const created = { ...chronicle, id: 'c2', name: 'Theo', age: '1 year' };
    session.setHouseholds([household]);
    mockClient({ chronicles: [chronicle, created] });
    vi.spyOn(defaultBffClient, 'createChronicle').mockResolvedValue(created);
    mockDialogResult({ name: 'Theo', age: '1 year' });

    await component.createChronicle();

    expect(defaultBffClient.createChronicle).toHaveBeenCalledWith('h1', 'Theo', {
      age: '1 year',
    });
    expect(defaultBffClient.listChronicles).toHaveBeenCalledWith('h1');
    expect(component.chronicles()).toHaveLength(2);
    expect(session.activeChronicleId()).toBe('c2');
    expect(component.statusTone()).toBe('success');
  });

  it('edits a chronicle and refreshes the scoped list', async () => {
    const updated = { ...chronicle, name: 'Mila Rose', age: '4 years' };
    session.setHouseholds([household]);
    mockClient({ chronicles: [updated] });
    vi.spyOn(defaultBffClient, 'updateChronicle').mockResolvedValue(updated);
    mockDialogResult({ name: 'Mila Rose', age: '4 years' });

    await component.editChronicle(chronicle);

    expect(defaultBffClient.updateChronicle).toHaveBeenCalledWith('c1', {
      name: 'Mila Rose',
      age: '4 years',
    });
    expect(component.chronicles()[0].name).toBe('Mila Rose');
    expect(component.statusTone()).toBe('success');
  });

  it('creates a contributor with role, alias, and cadence', async () => {
    const payload = {
      name: 'Bea Hansen',
      canonicalRelation: 'Cousin',
      displayAlias: 'Cousin Bea',
      role: 'Observer' as const,
      cadence: 'weekly' as const,
    };
    const created = { ...contributor, ...payload, id: 'p2' };
    session.setHouseholds([household]);
    mockClient({ contributors: [contributor, created] });
    vi.spyOn(defaultBffClient, 'createContributor').mockResolvedValue(created);
    mockDialogResult(payload);

    await component.createContributor();

    expect(defaultBffClient.createContributor).toHaveBeenCalledWith('h1', payload);
    expect(component.contributors()).toHaveLength(2);
    expect(component.statusTone()).toBe('success');
  });

  it('edits a contributor and refreshes the scoped list', async () => {
    const payload = {
      name: 'June Hansen',
      canonicalRelation: 'Grandmother',
      displayAlias: 'Nana',
      role: 'Owner' as const,
      cadence: 'special-occasions' as const,
    };
    const updated = { ...contributor, ...payload };
    session.setHouseholds([household]);
    mockClient({ contributors: [updated] });
    vi.spyOn(defaultBffClient, 'updateContributor').mockResolvedValue(updated);
    mockDialogResult(payload);

    await component.editContributor(contributor);

    expect(defaultBffClient.updateContributor).toHaveBeenCalledWith('p1', payload);
    expect(component.contributors()[0].displayAlias).toBe('Nana');
    expect(component.statusTone()).toBe('success');
  });

  it('creates an invitation and refreshes the scoped list', async () => {
    const payload = {
      role: 'Observer' as const,
      canonicalRelation: 'Aunt',
      expiresAt: '2027-05-01',
    };
    const created = {
      ...invite,
      ...payload,
      id: 'i2',
      status: 'pending' as const,
    };
    session.setHouseholds([household]);
    mockClient({ invites: [invite, created] });
    vi.spyOn(defaultBffClient, 'createInvite').mockResolvedValue(created);
    mockDialogResult(payload);

    await component.createInvitation();

    expect(defaultBffClient.createInvite).toHaveBeenCalledWith('h1', payload);
    expect(component.invites()).toHaveLength(2);
    expect(component.statusTone()).toBe('success');
  });

  it('revokes a pending invitation and refreshes its status', async () => {
    const revoked = { ...invite, status: 'revoked' as const };
    session.setHouseholds([household]);
    mockClient({ invites: [revoked] });
    vi.spyOn(defaultBffClient, 'updateInviteStatus').mockResolvedValue(revoked);

    await component.revokeInvitation(invite);

    expect(defaultBffClient.updateInviteStatus).toHaveBeenCalledWith('i1', 'revoked');
    expect(component.invites()[0].status).toBe('revoked');
    expect(component.statusTone()).toBe('success');
  });

  it('does not revoke an invitation that is not pending', async () => {
    session.setHouseholds([household]);
    mockClient();
    vi.spyOn(defaultBffClient, 'updateInviteStatus');

    await component.revokeInvitation({ ...invite, status: 'claimed' });

    expect(defaultBffClient.updateInviteStatus).not.toHaveBeenCalled();
  });

  it('does nothing when a create dialog is cancelled', async () => {
    session.setHouseholds([household]);
    mockClient();
    vi.spyOn(defaultBffClient, 'createHousehold');
    mockDialogResult(null);

    await component.createHousehold();

    expect(defaultBffClient.createHousehold).not.toHaveBeenCalled();
  });

  it('surfaces friendly BFF failure fallbacks in the status banner', async () => {
    session.setHouseholds([household]);
    mockClient();
    vi.spyOn(defaultBffClient, 'createHousehold').mockRejectedValue(new Error('boom'));
    mockDialogResult({ name: 'Broken Home' });

    await component.createHousehold();

    expect(component.statusTone()).toBe('error');
    expect(component.statusMessage()).toBe('We could not create the household. Please try again.');
    expect(component.statusMessage()).not.toContain('boom');
  });

  it('shows a friendly API error when loading administration fails', async () => {
    vi.spyOn(defaultBffClient, 'listHouseholds').mockResolvedValue([household]);
    vi.spyOn(defaultBffClient, 'listChronicles').mockResolvedValue([chronicle]);
    vi.spyOn(defaultBffClient, 'listInvites').mockResolvedValue([invite]);
    vi.spyOn(defaultBffClient, 'listContributors').mockRejectedValue(
      new ApiError(503, friendlyMessageForStatus(503), undefined, {
        path: '/api/contributors',
        technicalMessage: 'BFF request failed (503): /api/contributors',
      }),
    );

    await component.ngOnInit();

    expect(component.statusMessage()).toBe(
      'Something went wrong on our end. Please try again in a moment.',
    );
    expect(component.statusMessage()).not.toMatch(/BFF request failed|503|\/api\/contributors/);
  });

  it('uses a friendly fallback when creating a chronicle fails', async () => {
    session.setHouseholds([household]);
    mockClient();
    vi.spyOn(defaultBffClient, 'createChronicle').mockRejectedValue(new Error('boom'));
    mockDialogResult({ name: 'Child', age: '' });

    await component.createChronicle();

    expect(component.statusMessage()).toBe('We could not create the chronicle. Please try again.');
    expect(component.statusMessage()).not.toContain('boom');
  });
});
