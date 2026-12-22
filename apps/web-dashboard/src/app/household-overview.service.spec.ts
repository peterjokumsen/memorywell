import { TestBed } from '@angular/core/testing';
import type { ChildChronicle, Memory, ReviewFlag } from '@memorywell/ts-lib-domain';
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

describe('HouseholdOverviewService', () => {
  let service: HouseholdOverviewService;
  let api: ReturnType<typeof createMockApi>;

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
  const flag = {
    id: 'f1',
    type: 'memory',
    reason: 'r',
    score: 1,
    authorAlias: 'a',
    contentPreview: 'p',
    status: 'pending',
    timestamp: 't',
  } as ReviewFlag;

  beforeEach(() => {
    api = createMockApi();
    TestBed.configureTestingModule({
      providers: [{ provide: DashboardApiService, useValue: api }],
    });
    service = TestBed.inject(HouseholdOverviewService);
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('loads chronicles, pending flags for owners, and memories in one household request', async () => {
    api.listChronicles.mockResolvedValue([chronicle, chronicle2]);
    api.listFlags.mockResolvedValue([flag, { ...flag, id: 'f2', status: 'approved' }]);
    api.listMemoriesByHousehold.mockResolvedValue([memory]);

    const result = await service.load('h1', true);

    expect(api.listChronicles).toHaveBeenCalledWith('h1');
    expect(api.listFlags).toHaveBeenCalledWith('h1');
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

    expect(api.listFlags).not.toHaveBeenCalled();
    expect(result.pendingReviews).toBe(0);
  });

  it('distinguishes successful empty memories from a failed memory request', async () => {
    api.listChronicles.mockResolvedValue([chronicle]);
    api.listFlags.mockResolvedValue([]);
    api.listMemoriesByHousehold.mockResolvedValue([]);

    const result = await service.load('h1', true);

    expect(result.memories).toEqual([]);
    expect(result.memoriesUnavailable).toBeUndefined();
    expect(api.listMemoriesByHousehold).toHaveBeenCalledTimes(1);
  });

  it('marks memories unavailable instead of empty when the single household request fails', async () => {
    api.listChronicles.mockResolvedValue([chronicle, chronicle2]);
    api.listFlags.mockResolvedValue([]);
    api.listMemoriesByHousehold.mockRejectedValue(new Error('boom'));

    const result = await service.load('h1', true);

    expect(result.memories).toEqual([]);
    expect(result.memoriesUnavailable).toBe(true);
    expect(result.chronicles).toEqual([chronicle, chronicle2]);
    expect(api.listMemoriesByHousehold).toHaveBeenCalledTimes(1);
    expect(api.listMemoriesByHousehold).toHaveBeenCalledWith('h1', { limit: 20 });
    expect(api.listMemories).not.toHaveBeenCalled();
  });
});
