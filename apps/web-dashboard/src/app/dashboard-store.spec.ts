import { TestBed } from '@angular/core/testing';
import { MatDialog } from '@angular/material/dialog';
import { ApiError, friendlyMessageForStatus } from '@memorywell/ts-lib-api-client';
import type {
  ChildChronicle,
  Household,
  Memory,
  ReviewFlag,
  Role,
} from '@memorywell/ts-lib-domain';
import {
  AuthService,
  SessionContextService,
  createSessionResponse,
  sessionFetch,
} from '@memorywell/web-lib-auth';
import { of } from 'rxjs';
import { vi } from 'vitest';
import { DashboardApiService } from './dashboard-api.service';
import { DashboardStore } from './dashboard-store';
import { HouseholdOverview, HouseholdOverviewService } from './household-overview.service';

function deferred<T>() {
  let resolve: (value: T) => void = () => undefined;
  const promise = new Promise<T>((res) => {
    resolve = res;
  });
  return { promise, resolve };
}

describe('DashboardStore', () => {
  let store: DashboardStore;
  let session: SessionContextService;
  let auth: AuthService;
  let api: {
    listHouseholds: ReturnType<typeof vi.fn>;
    createHousehold: ReturnType<typeof vi.fn>;
    listChronicles: ReturnType<typeof vi.fn>;
    createChronicle: ReturnType<typeof vi.fn>;
    listFlags: ReturnType<typeof vi.fn>;
    listMemories: ReturnType<typeof vi.fn>;
    updateMemoryPrivacy: ReturnType<typeof vi.fn>;
  };
  let overview: { load: ReturnType<typeof vi.fn> };
  let dialog: { open: ReturnType<typeof vi.fn> };

  const household = { id: 'h1', name: 'Home' } as Household;
  const chronicle = {
    id: 'c1',
    name: 'Child',
    age: '5',
    avatar: '',
    memoryCount: 1,
    lastActivity: 'today',
  } as ChildChronicle;
  const memory = {
    id: 'm1',
    chronicleId: 'c1',
    authorName: 'A',
    authorAlias: 'Nana',
    authorRelation: 'x',
    date: '2026-01-02',
    text: 'First steps',
  } as Memory;

  function mockDialogResult(result: unknown): void {
    dialog.open.mockReturnValue({ afterClosed: () => of(result) });
  }

  async function setRole(role: Role): Promise<void> {
    await auth.loadSession(
      sessionFetch(createSessionResponse({ role, householdId: 'h1', contributorId: 'c1' })),
    );
  }

  beforeEach(async () => {
    api = {
      listHouseholds: vi.fn().mockResolvedValue([household]),
      createHousehold: vi.fn(),
      listChronicles: vi.fn().mockResolvedValue([chronicle]),
      createChronicle: vi.fn(),
      listFlags: vi.fn().mockResolvedValue([] as ReviewFlag[]),
      listMemories: vi.fn().mockResolvedValue([memory]),
      updateMemoryPrivacy: vi.fn(),
    };
    overview = {
      load: vi.fn().mockResolvedValue({
        chronicles: [chronicle],
        pendingReviews: 0,
        memories: [memory],
      } satisfies HouseholdOverview),
    };
    dialog = { open: vi.fn().mockReturnValue({ afterClosed: () => of(null) }) };
    await TestBed.configureTestingModule({
      providers: [
        DashboardStore,
        { provide: DashboardApiService, useValue: api },
        { provide: HouseholdOverviewService, useValue: overview },
        { provide: MatDialog, useValue: dialog },
      ],
    }).compileComponents();
    store = TestBed.inject(DashboardStore);
    session = TestBed.inject(SessionContextService);
    auth = TestBed.inject(AuthService);
    await setRole('Owner');
    session.setHouseholds([]);
    session.setChronicles([]);
    session.selectHousehold(null);
    session.selectChronicle(null);
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('loads households and the active household overview on init', async () => {
    await store.init();

    expect(api.listHouseholds).toHaveBeenCalled();
    expect(overview.load).toHaveBeenCalledWith('h1', true);
    expect(session.households()).toEqual([household]);
    expect(session.chronicles()).toEqual([chronicle]);
    expect(store.pendingReviews()).toBe(0);
    expect(store.recentMemories()).toEqual([memory]);
    expect(store.loading()).toBe(false);
  });

  it('loads household overview as non-owner when current role is not Owner', async () => {
    await setRole('Observer');

    await store.init();

    expect(store.isOwner()).toBe(false);
    expect(overview.load).toHaveBeenCalledWith('h1', false);
  });

  it('uses a friendly fallback when loading households fails', async () => {
    api.listHouseholds.mockRejectedValue(new Error('boom'));

    await store.init();

    expect(store.feedback().tone).toBe('error');
    expect(store.feedback().message).toBe('We could not load your dashboard. Please try again.');
    expect(store.feedback().message).not.toContain('boom');
  });

  it('hides technical API details when loading fails', async () => {
    api.listHouseholds.mockRejectedValue(
      new ApiError(503, friendlyMessageForStatus(503), undefined, {
        path: '/api/households',
        technicalMessage: 'BFF request failed (503): /api/households',
      }),
    );

    await store.init();

    expect(store.feedback().message).toBe(
      'Something went wrong on our end. Please try again in a moment.',
    );
    expect(store.feedback().message).not.toMatch(/BFF request failed|503|\/api\/households/);
  });

  it('discards stale household loads without clearing loading for the latest load', async () => {
    const first = deferred<HouseholdOverview>();
    const second = deferred<HouseholdOverview>();
    const secondChronicle = { ...chronicle, id: 'c2', name: 'Theo' };
    const secondMemory = { ...memory, id: 'm2', text: 'Newer' };
    overview.load.mockImplementation((householdId: string) =>
      householdId === 'h1' ? first.promise : second.promise,
    );

    const firstLoad = store.loadHousehold('h1');
    const secondLoad = store.loadHousehold('h2');
    second.resolve({
      chronicles: [secondChronicle],
      pendingReviews: 2,
      memories: [secondMemory],
    });
    await secondLoad;
    expect(store.loading()).toBe(false);

    first.resolve({ chronicles: [chronicle], pendingReviews: 5, memories: [memory] });
    await firstLoad;

    expect(session.chronicles()).toEqual([secondChronicle]);
    expect(store.pendingReviews()).toBe(2);
    expect(store.recentMemories()).toEqual([secondMemory]);
    expect(store.loading()).toBe(false);
  });

  it('onHouseholdChange selects the household and reloads', async () => {
    session.setHouseholds([household, { id: 'h2', name: 'Other' }]);

    await store.onHouseholdChange('h2');

    expect(session.activeHouseholdId()).toBe('h2');
    expect(overview.load).toHaveBeenCalledWith('h2', true);
  });

  it('guards household changes and dialog actions while busy', async () => {
    session.setHouseholds([household, { id: 'h2', name: 'Other' }]);
    store.busy.set(true);
    mockDialogResult('Other Home');

    await store.onHouseholdChange('h2');
    await store.createHousehold();

    expect(session.activeHouseholdId()).toBe('h1');
    expect(dialog.open).not.toHaveBeenCalled();
  });

  it('creates a household inline, refreshes the list, and makes it active', async () => {
    const created = { id: 'h2', name: 'Other Home' } as Household;
    api.listHouseholds.mockResolvedValue([household, created]);
    api.createHousehold.mockResolvedValue(created);
    overview.load.mockResolvedValue({ chronicles: [], pendingReviews: 0, memories: [] });
    mockDialogResult('Other Home');

    await store.createHousehold();

    expect(api.createHousehold).toHaveBeenCalledWith('Other Home');
    expect(session.activeHouseholdId()).toBe('h2');
    expect(overview.load).toHaveBeenCalledWith('h2', true);
    expect(store.feedback().tone).toBe('success');
    expect(store.feedback().message).toContain('Other Home');
    expect(store.busy()).toBe(false);
  });

  it('does not create a household when the dialog is canceled', async () => {
    mockDialogResult(null);

    await store.createHousehold();

    expect(dialog.open).toHaveBeenCalled();
    expect(api.createHousehold).not.toHaveBeenCalled();
  });

  it('uses a friendly fallback when creating a household fails', async () => {
    api.createHousehold.mockRejectedValue(new Error('boom'));
    mockDialogResult('Broken Home');

    await store.createHousehold();

    expect(store.feedback().message).toBe('We could not create the household. Please try again.');
    expect(store.feedback().message).not.toContain('boom');
    expect(store.busy()).toBe(false);
  });

  it('creates a chronicle for the selected household and makes it active', async () => {
    const created = {
      ...chronicle,
      id: 'c2',
      name: 'Theo',
      age: 'newborn',
      memoryCount: 0,
    } as ChildChronicle;
    session.setHouseholds([household]);
    api.createChronicle.mockResolvedValue(created);
    api.listChronicles.mockResolvedValue([chronicle, created]);
    mockDialogResult('Theo');

    await store.createChronicle();

    expect(api.createChronicle).toHaveBeenCalledWith('h1', 'Theo');
    expect(api.listChronicles).toHaveBeenCalledWith('h1');
    expect(session.chronicles()).toHaveLength(2);
    expect(session.activeChronicleId()).toBe('c2');
    expect(store.feedback().message).toContain('Theo');
  });

  it('reports an error when creating a chronicle without a household', async () => {
    mockDialogResult('Theo');

    await store.createChronicle();

    expect(dialog.open).not.toHaveBeenCalled();
    expect(store.feedback().tone).toBe('error');
    expect(store.feedback().message).toContain('household');
  });

  it('uses a friendly fallback when creating a chronicle fails', async () => {
    session.setHouseholds([household]);
    api.createChronicle.mockRejectedValue(new Error('boom'));
    mockDialogResult('Child');

    await store.createChronicle();

    expect(store.feedback().message).toBe('We could not create the chronicle. Please try again.');
    expect(store.feedback().message).not.toContain('boom');
  });

  it('pages recent memories with showMore', async () => {
    const memories = Array.from({ length: 6 }, (_, index) => ({
      ...memory,
      id: `m${index}`,
      date: `2026-01-0${index + 1}`,
      text: `Memory ${index}`,
    }));
    overview.load.mockResolvedValue({ chronicles: [chronicle], pendingReviews: 0, memories });

    await store.loadHousehold('h1');

    expect(store.recentMemories()).toHaveLength(5);
    expect(store.hasMore()).toBe(true);

    store.showMore();

    expect(store.recentMemories()).toHaveLength(6);
    expect(store.hasMore()).toBe(false);
  });

  it('toggles memory privacy for owners and updates the visible list', async () => {
    api.updateMemoryPrivacy.mockResolvedValue({ ...memory, isPrivate: true });
    await store.loadHousehold('h1');

    await store.toggleMemoryPrivacy(memory);

    expect(api.updateMemoryPrivacy).toHaveBeenCalledWith('m1', true);
    expect(store.recentMemories()[0].isPrivate).toBe(true);
    expect(store.feedback().message).toBe('Memory marked private.');
  });

  it('filters memories according to the signed-in role', async () => {
    await setRole('Observer');
    overview.load.mockResolvedValue({
      chronicles: [chronicle],
      pendingReviews: 0,
      memories: [memory, { ...memory, id: 'm2', isPrivate: true }],
    });

    await store.loadHousehold('h1');

    expect(store.recentMemories().map((item) => item.id)).toEqual(['m1']);
  });

  it('sets activity errors for failed household memory requests and clears them on retry', async () => {
    session.setHouseholds([household]);
    overview.load.mockResolvedValueOnce({
      chronicles: [chronicle],
      pendingReviews: 0,
      memories: [],
      memoriesUnavailable: true,
    });

    await store.loadHousehold('h1');

    expect(store.recentMemories()).toEqual([]);
    expect(store.activityError()).toBe('We could not load recent activity. Please try again.');

    overview.load.mockResolvedValue({
      chronicles: [chronicle],
      pendingReviews: 0,
      memories: [memory],
    });
    await store.reloadActivity();

    expect(store.activityError()).toBeNull();
    expect(store.recentMemories()).toEqual([memory]);
    expect(overview.load).toHaveBeenLastCalledWith('h1', true);
  });

  it('keeps a successful empty memory response distinct from a failed request', async () => {
    session.setHouseholds([household]);
    overview.load.mockResolvedValue({
      chronicles: [chronicle],
      pendingReviews: 0,
      memories: [],
    });

    await store.loadHousehold('h1');

    expect(store.recentMemories()).toEqual([]);
    expect(store.activityError()).toBeNull();
  });

  it('blocks household and chronicle creation for non-owner roles', async () => {
    await setRole('Full Contributor');

    await store.createHousehold();
    await store.createChronicle();

    expect(dialog.open).not.toHaveBeenCalled();
    expect(store.feedback().tone).toBe('error');
  });

  it('reports household load failures and supports retrying recent activity', async () => {
    overview.load.mockRejectedValueOnce(new Error('boom'));
    const failed = await store.loadHousehold('h1');
    expect(failed).toBe(false);
    expect(store.loadError()).toBe('We could not load this household. Please try again.');
    expect(store.feedback().tone).toBe('error');
    expect(store.feedback().message).toBe('We could not load this household. Please try again.');

    session.setHouseholds([household]);
    overview.load.mockResolvedValue({
      chronicles: [chronicle],
      pendingReviews: 0,
      memories: [memory],
    });
    await store.reloadActivity();
    expect(store.loadError()).toBeNull();
    expect(overview.load).toHaveBeenLastCalledWith('h1', true);
    expect(store.recentMemories()).toEqual([memory]);

    store.selectChronicle('c1');
    expect(session.activeChronicleId()).toBe('c1');

    session.selectHousehold(null);
    await store.reloadActivity();
    expect(overview.load).toHaveBeenCalledTimes(2);
  });

  it('refreshes the session and reloads the dashboard when access is confirmed', async () => {
    const originalLoad = auth.loadSession.bind(auth);
    const loadSession = vi
      .spyOn(auth, 'loadSession')
      .mockImplementation(() =>
        originalLoad(
          sessionFetch(
            createSessionResponse({ role: 'Owner', householdId: 'h1', contributorId: 'c1' }),
          ),
        ),
      );
    api.listHouseholds.mockClear();
    await store.refreshSession();

    expect(loadSession).toHaveBeenCalledTimes(1);
    expect(api.listHouseholds).toHaveBeenCalled();
    expect(store.loading()).toBe(false);
  });

  it('does not reload dashboard data when a session refresh fails', async () => {
    const originalLoad = auth.loadSession.bind(auth);
    vi.spyOn(auth, 'loadSession').mockImplementation(() => originalLoad(sessionFetch(503)));
    api.listHouseholds.mockClear();

    await store.refreshSession();

    expect(auth.state()).toBe('error');
    expect(api.listHouseholds).not.toHaveBeenCalled();
  });
});
