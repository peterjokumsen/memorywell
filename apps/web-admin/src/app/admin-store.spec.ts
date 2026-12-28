import { TestBed } from '@angular/core/testing';
import { ApiError, friendlyMessageForStatus } from '@memorywell/ts-lib-api-client';
import type { ChildChronicle, Contributor, Household, Invite } from '@memorywell/ts-lib-domain';
import { SessionContextService } from '@memorywell/web-lib-auth';
import { vi } from 'vitest';
import { AdminApiService } from './admin-api.service';
import { AdminDialogsService } from './admin-dialogs.service';
import { AdminStore } from './admin-store';

function deferred<T>() {
  let resolve: (value: T) => void = () => undefined;
  let reject: (reason?: unknown) => void = () => undefined;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

describe('AdminStore', () => {
  let store: AdminStore;
  let session: SessionContextService;
  let api: {
    listHouseholds: ReturnType<typeof vi.fn>;
    createHousehold: ReturnType<typeof vi.fn>;
    updateHousehold: ReturnType<typeof vi.fn>;
    listChronicles: ReturnType<typeof vi.fn>;
    createChronicle: ReturnType<typeof vi.fn>;
    updateChronicle: ReturnType<typeof vi.fn>;
    listContributors: ReturnType<typeof vi.fn>;
    createContributor: ReturnType<typeof vi.fn>;
    updateContributor: ReturnType<typeof vi.fn>;
    listInvites: ReturnType<typeof vi.fn>;
    createInvite: ReturnType<typeof vi.fn>;
    updateInviteStatus: ReturnType<typeof vi.fn>;
  };
  let dialogs: {
    openHouseholdDialog: ReturnType<typeof vi.fn>;
    openChronicleDialog: ReturnType<typeof vi.fn>;
    openContributorDialog: ReturnType<typeof vi.fn>;
    openInviteDialog: ReturnType<typeof vi.fn>;
    confirmRevokeInvitation: ReturnType<typeof vi.fn>;
  };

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
    displayAlias: { c1: 'Grandma June' },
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

  beforeEach(async () => {
    api = {
      listHouseholds: vi.fn().mockResolvedValue([household]),
      createHousehold: vi.fn(),
      updateHousehold: vi.fn(),
      listChronicles: vi.fn().mockResolvedValue([chronicle]),
      createChronicle: vi.fn(),
      updateChronicle: vi.fn(),
      listContributors: vi.fn().mockResolvedValue([contributor]),
      createContributor: vi.fn(),
      updateContributor: vi.fn(),
      listInvites: vi.fn().mockResolvedValue([invite]),
      createInvite: vi.fn(),
      updateInviteStatus: vi.fn(),
    };
    dialogs = {
      openHouseholdDialog: vi.fn().mockResolvedValue(null),
      openChronicleDialog: vi.fn().mockResolvedValue(null),
      openContributorDialog: vi.fn().mockResolvedValue(null),
      openInviteDialog: vi.fn().mockResolvedValue(null),
      confirmRevokeInvitation: vi.fn().mockResolvedValue(true),
    };
    await TestBed.configureTestingModule({
      providers: [
        AdminStore,
        { provide: AdminApiService, useValue: api },
        { provide: AdminDialogsService, useValue: dialogs },
      ],
    }).compileComponents();
    store = TestBed.inject(AdminStore);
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
    await store.init();

    expect(api.listHouseholds).toHaveBeenCalled();
    expect(api.listChronicles).toHaveBeenCalledWith('h1');
    expect(api.listContributors).toHaveBeenCalledWith('h1');
    expect(api.listInvites).toHaveBeenCalledWith('h1');
    expect(session.households()).toEqual([household]);
    expect(store.chronicles()).toEqual([chronicle]);
    expect(store.contributors()).toEqual([contributor]);
    expect(store.invites()).toEqual([invite]);
    expect(store.loading()).toBe(false);
  });

  it('shows a friendly API error when loading administration fails', async () => {
    api.listContributors.mockRejectedValue(
      new ApiError(503, friendlyMessageForStatus(503), undefined, {
        path: '/api/contributors',
        technicalMessage: 'BFF request failed (503): /api/contributors',
      }),
    );

    await store.init();

    expect(store.feedback().tone).toBe('error');
    expect(store.feedback().message).toBe(
      'Something went wrong on our end. Please try again in a moment.',
    );
    expect(store.feedback().message).not.toMatch(/BFF request failed|503|\/api\/contributors/);
  });

  it('uses a friendly fallback when loading households fails', async () => {
    api.listHouseholds.mockRejectedValue(new Error('boom'));

    await store.init();

    expect(store.feedback().message).toBe('We could not load administration. Please try again.');
    expect(store.feedback().message).not.toContain('boom');
  });

  it('selects another household and reloads its scoped details', async () => {
    session.setHouseholds([household, household2]);

    await store.selectHousehold('h2');

    expect(session.activeHouseholdId()).toBe('h2');
    expect(api.listChronicles).toHaveBeenCalledWith('h2');
    expect(api.listContributors).toHaveBeenCalledWith('h2');
    expect(api.listInvites).toHaveBeenCalledWith('h2');
  });

  it('shows a friendly fallback when selecting a household fails', async () => {
    session.setHouseholds([household, household2]);
    api.listChronicles.mockRejectedValue(new Error('boom'));

    await store.selectHousehold('h2');

    expect(store.feedback().message).toBe('We could not load this household. Please try again.');
    expect(store.busy()).toBe(false);
  });

  it('ignores stale household detail responses', async () => {
    const first = deferred<ChildChronicle[]>();
    const second = deferred<ChildChronicle[]>();
    const secondChronicle = { ...chronicle, id: 'c2', name: 'Theo' };
    api.listChronicles.mockImplementation((householdId: string) =>
      householdId === 'h1' ? first.promise : second.promise,
    );

    session.selectHousehold('h2');
    const firstLoad = store.loadHousehold('h1');
    const secondLoad = store.loadHousehold('h2');
    second.resolve([secondChronicle]);
    await secondLoad;
    first.resolve([chronicle]);
    await firstLoad;

    expect(store.chronicles()).toEqual([secondChronicle]);
  });

  it('does nothing when a create dialog is canceled', async () => {
    await store.createHousehold();

    expect(dialogs.openHouseholdDialog).toHaveBeenCalled();
    expect(api.createHousehold).not.toHaveBeenCalled();
  });

  it('creates a household, refreshes the list, and makes it active', async () => {
    api.listHouseholds.mockResolvedValue([household, household2]);
    api.createHousehold.mockResolvedValue(household2);
    dialogs.openHouseholdDialog.mockResolvedValue({ name: 'Second Home' });

    await store.createHousehold();

    expect(api.createHousehold).toHaveBeenCalledWith('Second Home');
    expect(session.activeHouseholdId()).toBe('h2');
    expect(api.listChronicles).toHaveBeenCalledWith('h2');
    expect(store.feedback().tone).toBe('success');
    expect(store.feedback().message).toContain('Second Home');
  });

  it('edits a household and refreshes the list from the BFF', async () => {
    const renamed = { ...household, name: 'Renamed Home' };
    api.listHouseholds.mockResolvedValue([renamed]);
    api.updateHousehold.mockResolvedValue(renamed);
    dialogs.openHouseholdDialog.mockResolvedValue({ name: 'Renamed Home' });

    await store.editHousehold(household);

    expect(api.updateHousehold).toHaveBeenCalledWith('h1', 'Renamed Home');
    expect(session.households()[0].name).toBe('Renamed Home');
    expect(store.feedback().tone).toBe('success');
  });

  it('guards dialogs while another mutation is busy', async () => {
    const pending = deferred<Household>();
    api.createHousehold.mockReturnValue(pending.promise);
    dialogs.openHouseholdDialog.mockResolvedValue({ name: 'Second Home' });

    const first = store.createHousehold();
    await new Promise((resolve) => setTimeout(resolve));
    expect(store.busy()).toBe(true);
    dialogs.openHouseholdDialog.mockClear();

    await store.createHousehold();

    expect(dialogs.openHouseholdDialog).not.toHaveBeenCalled();
    pending.resolve(household2);
    await first;
  });

  it('reports no-household errors without opening dialogs', async () => {
    const cases: Array<[() => Promise<void>, string]> = [
      [() => store.createChronicle(), 'Select a household before creating a chronicle.'],
      [() => store.editChronicle(chronicle), 'Select a household before editing a chronicle.'],
      [() => store.createContributor(), 'Select a household before adding a contributor.'],
      [
        () => store.editContributor(contributor),
        'Select a household before editing a contributor.',
      ],
      [() => store.createInvitation(), 'Select a household before creating an invitation.'],
      [() => store.revokeInvitation(invite), 'Select a household before revoking an invitation.'],
    ];

    for (const [action, message] of cases) {
      await action();
      expect(store.feedback().message).toBe(message);
      expect(store.feedback().tone).toBe('error');
    }
    expect(dialogs.openChronicleDialog).not.toHaveBeenCalled();
    expect(dialogs.openContributorDialog).not.toHaveBeenCalled();
    expect(dialogs.openInviteDialog).not.toHaveBeenCalled();
  });

  it('creates a chronicle for the active household and activates it', async () => {
    const created = { ...chronicle, id: 'c2', name: 'Theo', age: '1 year' };
    session.setHouseholds([household]);
    api.listChronicles.mockResolvedValue([chronicle, created]);
    api.createChronicle.mockResolvedValue(created);
    dialogs.openChronicleDialog.mockResolvedValue({ name: 'Theo', age: '1 year' });

    await store.createChronicle();

    expect(api.createChronicle).toHaveBeenCalledWith('h1', { name: 'Theo', age: '1 year' });
    expect(api.listChronicles).toHaveBeenCalledWith('h1');
    expect(store.chronicles()).toHaveLength(2);
    expect(session.activeChronicleId()).toBe('c2');
    expect(store.feedback().tone).toBe('success');
  });

  it('edits a chronicle and refreshes the scoped list', async () => {
    const updated = { ...chronicle, name: 'Mila Rose', age: '4 years' };
    session.setHouseholds([household]);
    api.listChronicles.mockResolvedValue([updated]);
    api.updateChronicle.mockResolvedValue(updated);
    dialogs.openChronicleDialog.mockResolvedValue({ name: 'Mila Rose', age: '4 years' });

    await store.editChronicle(chronicle);

    expect(api.updateChronicle).toHaveBeenCalledWith('c1', {
      name: 'Mila Rose',
      age: '4 years',
    });
    expect(store.chronicles()[0].name).toBe('Mila Rose');
    expect(store.feedback().tone).toBe('success');
  });

  it('creates a contributor with role, alias, and cadence', async () => {
    const payload = {
      name: 'Bea Hansen',
      canonicalRelation: 'Cousin',
      displayAlias: { c1: 'Cousin Bea' },
      role: 'Observer' as const,
      cadence: 'weekly' as const,
      promptCadence: { c1: 'weekly' as const },
    };
    const created = { ...contributor, ...payload, id: 'p2' };
    session.setHouseholds([household]);
    api.listContributors.mockResolvedValue([contributor, created]);
    api.createContributor.mockResolvedValue(created);
    dialogs.openContributorDialog.mockResolvedValue(payload);

    await store.createContributor();

    expect(api.createContributor).toHaveBeenCalledWith('h1', payload);
    expect(store.contributors()).toHaveLength(2);
    expect(store.feedback().tone).toBe('success');
    expect(store.feedback().message).toContain('Cousin Bea');
  });

  it('edits a contributor and refreshes the scoped list', async () => {
    const payload = {
      name: 'June Hansen',
      canonicalRelation: 'Grandmother',
      displayAlias: { c1: 'Nana' },
      role: 'Owner' as const,
      cadence: 'special-occasions' as const,
      promptCadence: { c1: 'special-occasions' as const },
    };
    const updated = { ...contributor, ...payload };
    session.setHouseholds([household]);
    api.listContributors.mockResolvedValue([updated]);
    api.updateContributor.mockResolvedValue(updated);
    dialogs.openContributorDialog.mockResolvedValue(payload);

    await store.editContributor(contributor);

    expect(api.updateContributor).toHaveBeenCalledWith('p1', payload);
    expect(store.contributors()[0].displayAlias).toEqual({ c1: 'Nana' });
    expect(store.feedback().tone).toBe('success');
    expect(store.feedback().message).toContain('Nana');
  });

  it('creates an invitation and refreshes the scoped list', async () => {
    const payload = {
      role: 'Observer' as const,
      canonicalRelation: 'Aunt',
      expiresAt: '2027-05-01',
    };
    const created = { ...invite, ...payload, id: 'i2', status: 'pending' as const };
    session.setHouseholds([household]);
    api.listInvites.mockResolvedValue([invite, created]);
    api.createInvite.mockResolvedValue(created);
    dialogs.openInviteDialog.mockResolvedValue(payload);

    await store.createInvitation();

    expect(api.createInvite).toHaveBeenCalledWith('h1', payload);
    expect(store.invites()).toHaveLength(2);
    expect(store.feedback().tone).toBe('success');
  });

  it('revokes a pending invitation and refreshes its status', async () => {
    const revoked = { ...invite, status: 'revoked' as const };
    session.setHouseholds([household]);
    api.listInvites.mockResolvedValue([revoked]);
    api.updateInviteStatus.mockResolvedValue(revoked);

    await store.revokeInvitation(invite);

    expect(api.updateInviteStatus).toHaveBeenCalledWith('i1', 'revoked');
    expect(store.invites()[0].status).toBe('revoked');
    expect(store.feedback().tone).toBe('success');
  });

  it('shows a friendly fallback when revoking an invitation fails', async () => {
    session.setHouseholds([household]);
    api.updateInviteStatus.mockRejectedValue(new Error('boom'));

    await store.revokeInvitation(invite);

    expect(store.feedback().message).toBe('We could not revoke the invitation. Please try again.');
    expect(store.feedback().message).not.toContain('boom');
  });

  it('does not revoke an invitation that is not pending', async () => {
    session.setHouseholds([household]);

    await store.revokeInvitation({ ...invite, status: 'claimed' });

    expect(api.updateInviteStatus).not.toHaveBeenCalled();
    expect(dialogs.confirmRevokeInvitation).not.toHaveBeenCalled();
  });

  it('does not revoke an invitation when confirmation is canceled', async () => {
    session.setHouseholds([household]);
    dialogs.confirmRevokeInvitation.mockResolvedValue(false);

    await store.revokeInvitation(invite);

    expect(dialogs.confirmRevokeInvitation).toHaveBeenCalledWith(invite);
    expect(api.updateInviteStatus).not.toHaveBeenCalled();
    expect(store.busy()).toBe(false);
  });

  it('uses a friendly fallback when creating a chronicle fails', async () => {
    session.setHouseholds([household]);
    api.createChronicle.mockRejectedValue(new Error('boom'));
    dialogs.openChronicleDialog.mockResolvedValue({ name: 'Child', age: '' });

    await store.createChronicle();

    expect(store.feedback().message).toBe('We could not create the chronicle. Please try again.');
    expect(store.feedback().message).not.toContain('boom');
  });

  it('clears household details when no household is selected', async () => {
    await store.loadHousehold(null);
    expect(store.chronicles()).toEqual([]);
    expect(store.contributors()).toEqual([]);
    expect(store.invites()).toEqual([]);
  });

  it('reports initial load errors through loadError and retry state', async () => {
    const api = TestBed.inject(AdminApiService);
    vi.spyOn(api, 'listHouseholds').mockRejectedValueOnce(new Error('boom'));
    await store.init();
    expect(store.loadError()).toBe('We could not load administration. Please try again.');
    expect(store.loading()).toBe(false);
  });
});
