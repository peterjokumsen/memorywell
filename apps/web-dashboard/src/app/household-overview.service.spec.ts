import { TestBed } from '@angular/core/testing';
import type { ChildChronicle, Memory } from '@memorywell/ts-lib-domain';
import { ReviewFlagsService } from '@memorywell/web-lib-auth';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { DashboardApiService } from './dashboard-api.service';
import { HouseholdOverviewService } from './household-overview.service';

function createMockApi() {
  return {
    listChronicles: vi.fn(),
    listFlags: vi.fn(),
    listMemories: vi.fn(),
    listMemoriesByHousehold: vi.fn(),
  };
}

function createMockReviewFlags() {
  return { pendingCountFor: vi.fn() };
}

function deferred<T>() {
  let resolve: (value: T) => void = () => undefined;
  let reject: (reason?: unknown) => void = () => undefined;
  const promise = new Promise<T>((res, rej) => {
    resolve = res;
    reject = rej;
  });
  return { promise, resolve, reject };
}

describe('HouseholdOverviewService', () => {
  let service: HouseholdOverviewService;
  let api: ReturnType<typeof createMockApi>;
  let reviewFlags: ReturnType<typeof createMockReviewFlags>;

  const chronicle = {
    id: 'c1',
    householdId: 'h1',
    name: 'Mila',
    age: '3',
    avatar: '',
    memoryCount: 1,
    lastActivity: '',
  } as ChildChronicle;
  const chronicle2 = { ...chronicle, id: 'c2', name: 'Theo' } as ChildChronicle;
  const memory = {
    id: 'm1',
    chronicleId: 'c1',
    authorName: 'A',
    authorAlias: 'Nana',
    authorRelation: 'Grandmother',
    date: '2026-01-01',
    text: 'First',
  } as Memory;

  beforeEach(() => {
    api = createMockApi();
    reviewFlags = createMockReviewFlags();
    TestBed.configureTestingModule({
      providers: [
        { provide: DashboardApiService, useValue: api },
        { provide: ReviewFlagsService, useValue: reviewFlags },
      ],
    });
    service = TestBed.inject(HouseholdOverviewService);
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('loads chronicles, pending flags for owners, and memories in one household request', async () => {
    api.listChronicles.mockResolvedValue([chronicle, chronicle2]);
    reviewFlags.pendingCountFor.mockResolvedValue(1);
    api.listMemoriesByHousehold.mockResolvedValue([memory]);

    const result = await service.load('h1', true);

    expect(api.listChronicles).toHaveBeenCalledWith('h1');
    expect(reviewFlags.pendingCountFor).toHaveBeenCalledWith('h1');
    expect(api.listFlags).not.toHaveBeenCalled();
    expect(api.listMemoriesByHousehold).toHaveBeenCalledWith('h1', { limit: 20 });
    expect(api.listMemories).not.toHaveBeenCalled();
    expect(result.chronicles).toEqual([chronicle, chronicle2]);
    expect(result.pendingReviews).toBe(1);
    expect(result.memories).toEqual([memory]);
  });

  it('does not request flags for non-owners', async () => {
    api.listChronicles.mockResolvedValue([chronicle]);
    api.listMemoriesByHousehold.mockResolvedValue([memory]);

    const result = await service.load('h1', false);

    expect(reviewFlags.pendingCountFor).not.toHaveBeenCalled();
    expect(result.pendingReviews).toBe(0);
  });

  it('distinguishes successful empty memories from a failed memory request', async () => {
    api.listChronicles.mockResolvedValue([chronicle]);
    reviewFlags.pendingCountFor.mockResolvedValue(0);
    api.listMemoriesByHousehold.mockResolvedValue([]);

    const result = await service.load('h1', true);

    expect(result.memories).toEqual([]);
    expect(result.memoriesUnavailable).toBeUndefined();
    expect(api.listMemoriesByHousehold).toHaveBeenCalledTimes(1);
  });

  it('marks memories unavailable instead of empty when the single household request fails', async () => {
    api.listChronicles.mockResolvedValue([chronicle, chronicle2]);
    reviewFlags.pendingCountFor.mockResolvedValue(0);
    api.listMemoriesByHousehold.mockRejectedValue(new Error('boom'));

    const result = await service.load('h1', true);

    expect(result.memories).toEqual([]);
    expect(result.memoriesUnavailable).toBe(true);
    expect(result.chronicles).toEqual([chronicle, chronicle2]);
    expect(api.listMemoriesByHousehold).toHaveBeenCalledTimes(1);
    expect(api.listMemoriesByHousehold).toHaveBeenCalledWith('h1', { limit: 20 });
    expect(api.listMemories).not.toHaveBeenCalled();
  });

  it('starts chronicles, pending reviews and memories together in parallel', async () => {
    const chronicles = deferred<ChildChronicle[]>();
    const reviews = deferred<number>();
    const memories = deferred<Memory[]>();
    api.listChronicles.mockReturnValue(chronicles.promise);
    reviewFlags.pendingCountFor.mockReturnValue(reviews.promise);
    api.listMemoriesByHousehold.mockReturnValue(memories.promise);

    const pending = service.load('h1', true);
    expect(api.listChronicles).toHaveBeenCalledTimes(1);
    expect(reviewFlags.pendingCountFor).toHaveBeenCalledTimes(1);
    expect(api.listMemoriesByHousehold).toHaveBeenCalledTimes(1);

    chronicles.resolve([chronicle]);
    reviews.resolve(2);
    memories.resolve([memory]);
    await expect(pending).resolves.toEqual({
      chronicles: [chronicle],
      pendingReviews: 2,
      memories: [memory],
    });
  });

  it('propagates pending-review request failures without hiding the other parallel work', async () => {
    api.listChronicles.mockResolvedValue([chronicle]);
    reviewFlags.pendingCountFor.mockRejectedValue(new Error('flags down'));
    api.listMemoriesByHousehold.mockResolvedValue([memory]);

    await expect(service.load('h1', true)).rejects.toThrow('flags down');
  });
});
