import { TestBed } from '@angular/core/testing';
import { defaultBffClient, UserFacingError } from '@memorywell/ts-lib-api-client';
import type { ReviewFlag } from '@memorywell/ts-lib-domain';
import { vi } from 'vitest';
import { ReviewFlagDocument } from './review-flag.model';
import { ReviewQueueService } from './review-queue.service';

describe('ReviewQueueService', () => {
  let service: ReviewQueueService;

  const aliasFlag: ReviewFlagDocument = {
    id: 'f2',
    type: 'alias',
    reason: 'Alias change requested',
    score: 0.4,
    authorAlias: 'Auntie',
    contentPreview: 'Auntie → Aunt',
    requestedAlias: 'Aunt',
    status: 'pending',
    timestamp: '2026-01-01T00:00:00Z',
    contributorId: 'contrib-1',
    chronicleId: 'chron-1',
    householdId: 'hh-1',
  };

  beforeEach(() => {
    TestBed.configureTestingModule({});
    service = TestBed.inject(ReviewQueueService);
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('applies an alias with a single endpoint call and returns the updated flag', async () => {
    const updated: ReviewFlag = { ...aliasFlag, status: 'approved' };
    const apply = vi.spyOn(defaultBffClient, 'applyAlias').mockResolvedValue(updated);
    const listContributors = vi.spyOn(defaultBffClient, 'listContributors');
    const patch = vi.spyOn(defaultBffClient, 'patch');
    const create = vi.spyOn(defaultBffClient, 'create');
    const updateFlagStatus = vi.spyOn(defaultBffClient, 'updateFlagStatus');
    const remove = vi.spyOn(defaultBffClient, 'delete');

    const result = await service.applyAlias(aliasFlag);

    expect(result).toEqual(updated);
    expect(apply).toHaveBeenCalledTimes(1);
    expect(apply).toHaveBeenCalledWith('f2');
    expect(listContributors).not.toHaveBeenCalled();
    expect(patch).not.toHaveBeenCalled();
    expect(create).not.toHaveBeenCalled();
    expect(updateFlagStatus).not.toHaveBeenCalled();
    expect(remove).not.toHaveBeenCalled();
  });

  it('wraps apply failures in a clear user-facing message', async () => {
    const failure = new Error('BFF request failed (500): /api/review/alias/f2/apply');
    vi.spyOn(defaultBffClient, 'applyAlias').mockRejectedValue(failure);

    const error = await service.applyAlias(aliasFlag).catch((err: unknown) => err);

    expect(error).toBeInstanceOf(UserFacingError);
    expect((error as Error).message).toBe(
      'We could not apply this alias change. Please try again.',
    );
    expect((error as Error).message).not.toContain('BFF request failed');
    expect((error as Error & { cause?: unknown }).cause).toBe(failure);
  });

  it('rejects when the request lacks a flag id', async () => {
    const apply = vi.spyOn(defaultBffClient, 'applyAlias');

    await expect(service.applyAlias({ ...aliasFlag, id: '' })).rejects.toThrow(
      'missing its flag id',
    );
    expect(apply).not.toHaveBeenCalled();
  });
});
