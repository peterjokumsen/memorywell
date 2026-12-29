import { TestBed } from '@angular/core/testing';
import { MatDialog } from '@angular/material/dialog';
import type { ChildChronicle, Household, Memory } from '@memorywell/ts-lib-domain';
import {
  AuthService,
  createSessionResponse,
  SessionContextService,
  sessionFetch,
} from '@memorywell/web-lib-auth';
import { of } from 'rxjs';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { DashboardApiService } from './dashboard-api.service';
import { DashboardStore } from './dashboard-store';
import {
  HouseholdOverviewService,
  type HouseholdOverviewMemories,
  type HouseholdOverviewTasks,
} from './household-overview.service';

function deferred<T>() {
  let resolve: (value: T) => void = () => undefined;
  let reject: (reason?: unknown) => void = () => undefined;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

async function flush(): Promise<void> {
  await Promise.resolve();
  await Promise.resolve();
}

describe('DashboardStore orchestration', () => {
  let store: DashboardStore;
  let auth: AuthService;
  let session: SessionContextService;
  let start: ReturnType<typeof vi.fn>;
  let api: { listHouseholds: ReturnType<typeof vi.fn> };

  const household = { id: 'h1', name: 'Home' } as Household;
  const chronicle = {
    id: 'c1',
    householdId: 'h1',
    name: 'Mila',
    age: '3',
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

  function tasks(
    chronicles: Promise<ChildChronicle[]>,
    pendingReviews: Promise<number>,
    memories: Promise<HouseholdOverviewMemories>,
  ): HouseholdOverviewTasks {
    return { chronicles, pendingReviews, memories };
  }

  beforeEach(async () => {
    start = vi.fn();
    api = { listHouseholds: vi.fn().mockResolvedValue([household]) };
    await TestBed.configureTestingModule({
      providers: [
        DashboardStore,
        { provide: DashboardApiService, useValue: api },
        {
          provide: HouseholdOverviewService,
          useValue: { start, load: vi.fn() },
        },
        {
          provide: MatDialog,
          useValue: { open: vi.fn().mockReturnValue({ afterClosed: () => of(null) }) },
        },
      ],
    }).compileComponents();
    auth = TestBed.inject(AuthService);
    session = TestBed.inject(SessionContextService);
    await auth.loadSession(
      sessionFetch(
        createSessionResponse({
          role: 'Owner',
          userId: 'user-1',
          householdId: 'h1',
          contributorId: 'contrib-1',
        }),
      ),
    );
    session.setHouseholds([household]);
    store = TestBed.inject(DashboardStore);
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('starts all requests together and progressively renders chronicles before activity', async () => {
    const chronicles = deferred<ChildChronicle[]>();
    const reviews = deferred<number>();
    const memories = deferred<HouseholdOverviewMemories>();
    start.mockReturnValue(tasks(chronicles.promise, reviews.promise, memories.promise));

    const load = store.loadHousehold('h1');
    expect(start).toHaveBeenCalledTimes(1);
    expect(start).toHaveBeenCalledWith('h1', true);
    expect(store.loading()).toBe(true);
    expect(store.loadingActivity()).toBe(true);

    chronicles.resolve([chronicle]);
    await flush();
    expect(session.chronicles()).toEqual([chronicle]);
    expect(store.loading()).toBe(false);
    expect(store.loadingActivity()).toBe(true);

    reviews.resolve(3);
    await flush();
    expect(store.pendingReviews()).toBe(3);
    expect(store.loadingActivity()).toBe(true);

    memories.resolve({ memories: [memory] });
    await flush();
    await expect(load).resolves.toBe(true);
    expect(store.recentMemories()).toEqual([memory]);
    expect(store.loadingActivity()).toBe(false);
    expect(store.activityError()).toBeNull();
  });

  it('shows activity errors progressively without discarding chronicles', async () => {
    const chronicles = deferred<ChildChronicle[]>();
    const reviews = deferred<number>();
    const memories = deferred<HouseholdOverviewMemories>();
    start.mockReturnValue(tasks(chronicles.promise, reviews.promise, memories.promise));

    const load = store.loadHousehold('h1');
    chronicles.resolve([chronicle]);
    reviews.resolve(0);
    memories.resolve({ memories: [], memoriesUnavailable: true });
    await expect(load).resolves.toBe(true);
    expect(session.chronicles()).toEqual([chronicle]);
    expect(store.activityError()).toBe('We could not load recent activity. Please try again.');
    expect(store.loading()).toBe(false);
    expect(store.loadingActivity()).toBe(false);
  });

  it('fails closed when the review request fails and ignores late stale results', async () => {
    const chronicles = deferred<ChildChronicle[]>();
    const reviews = deferred<number>();
    const memories = deferred<HouseholdOverviewMemories>();
    start.mockReturnValue(tasks(chronicles.promise, reviews.promise, memories.promise));

    const load = store.loadHousehold('h1');
    reviews.reject(new Error('flags down'));
    await flush();
    await expect(load).resolves.toBe(false);
    expect(store.loadError()).toBe('We could not load this household. Please try again.');
    expect(store.loading()).toBe(false);

    chronicles.resolve([chronicle]);
    memories.resolve({ memories: [memory] });
    await flush();
    expect(session.chronicles()).toEqual([]);
    expect(store.recentMemories()).toEqual([]);
  });

  it('discards stale results on household switch and when signing out or changing user', async () => {
    const firstChronicles = deferred<ChildChronicle[]>();
    const firstReviews = deferred<number>();
    const firstMemories = deferred<HouseholdOverviewMemories>();
    const secondChronicles = deferred<ChildChronicle[]>();
    const secondReviews = deferred<number>();
    const secondMemories = deferred<HouseholdOverviewMemories>();
    start
      .mockReturnValueOnce(
        tasks(firstChronicles.promise, firstReviews.promise, firstMemories.promise),
      )
      .mockReturnValueOnce(
        tasks(secondChronicles.promise, secondReviews.promise, secondMemories.promise),
      );

    const firstLoad = store.loadHousehold('h1');
    session.selectHousehold('h2');
    const secondLoad = store.loadHousehold('h2');
    secondChronicles.resolve([{ ...chronicle, id: 'c2', name: 'Theo' }]);
    secondReviews.resolve(1);
    secondMemories.resolve({ memories: [{ ...memory, id: 'm2', text: 'Second' }] });
    await expect(secondLoad).resolves.toBe(true);

    firstChronicles.resolve([chronicle]);
    firstReviews.resolve(9);
    firstMemories.resolve({ memories: [memory], memoriesUnavailable: true });
    await expect(firstLoad).resolves.toBe(false);
    expect(session.chronicles().map((item) => item.id)).toEqual(['c2']);
    expect(store.pendingReviews()).toBe(1);
    expect(store.recentMemories().map((item) => item.id)).toEqual(['m2']);

    const staleChronicles = deferred<ChildChronicle[]>();
    const staleReviews = deferred<number>();
    const staleMemories = deferred<HouseholdOverviewMemories>();
    start.mockReturnValueOnce(
      tasks(staleChronicles.promise, staleReviews.promise, staleMemories.promise),
    );
    const pending = store.loadHousehold('h2');
    auth.signOut();
    staleChronicles.resolve([chronicle]);
    staleReviews.resolve(4);
    staleMemories.resolve({ memories: [memory] });
    await expect(pending).resolves.toBe(false);
    expect(store.pendingReviews()).toBe(0);
    expect(store.recentMemories()).toEqual([]);
  });

  it('does not reload or duplicate requests when switching chronicles', async () => {
    start.mockReturnValue({
      chronicles: Promise.resolve([chronicle, { ...chronicle, id: 'c2', name: 'Theo' }]),
      pendingReviews: Promise.resolve(0),
      memories: Promise.resolve({ memories: [memory] }),
    });
    await expect(store.loadHousehold('h1')).resolves.toBe(true);
    store.selectChronicle('c2');
    await flush();
    expect(start).toHaveBeenCalledTimes(1);
    expect(session.activeChronicleId()).toBe('c2');
  });

  it('ignores stale household list responses after authentication changes', async () => {
    const households = deferred<Household[]>();
    api.listHouseholds.mockReturnValue(households.promise);
    const init = store.init();
    auth.signOut();
    households.resolve([household]);
    await init;
    expect(session.households()).toEqual([]);
    expect(store.loading()).toBe(false);
  });
});
