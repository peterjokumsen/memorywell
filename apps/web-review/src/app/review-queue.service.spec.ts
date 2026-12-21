import { TestBed } from '@angular/core/testing';
import { defaultBffClient } from '@memorywell/ts-lib-api-client';
import type { Contributor } from '@memorywell/ts-lib-domain';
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

  it('applies an alias in contributor → history → flag order', async () => {
    vi.spyOn(defaultBffClient, 'listContributors').mockResolvedValue([
      { id: 'contrib-1', displayAlias: { 'chron-1': 'Auntie' } } as unknown as Contributor,
    ]);
    const calls: string[] = [];
    vi.spyOn(defaultBffClient, 'patch').mockImplementation(async (entity, id, body) => {
      calls.push(`patch:${entity}:${id}`);
      if (entity === 'contributors') {
        expect(body).toEqual({ displayAlias: { 'chron-1': 'Aunt' } });
      }
      return {};
    });
    vi.spyOn(defaultBffClient, 'create').mockImplementation(async (entity, body) => {
      calls.push(`create:${entity}`);
      expect(body).toMatchObject({
        chronicleId: 'chron-1',
        householdId: 'hh-1',
        contributorId: 'contrib-1',
        previousAlias: 'Auntie',
        newAlias: 'Aunt',
        sourceFlagId: 'f2',
      });
      return { id: 'history-1' };
    });
    vi.spyOn(defaultBffClient, 'updateFlagStatus').mockImplementation(async () => {
      calls.push('flag');
      return { ...aliasFlag, status: 'approved' };
    });

    await service.applyAlias(aliasFlag);

    expect(calls).toEqual(['patch:contributors:contrib-1', 'create:alias-history', 'flag']);
  });

  it('prefers explicit context over the document fields', async () => {
    vi.spyOn(defaultBffClient, 'listContributors').mockResolvedValue([
      { id: 'contrib-1', displayAlias: { 'chron-1': 'Auntie' } } as unknown as Contributor,
    ]);
    const patch = vi.spyOn(defaultBffClient, 'patch').mockResolvedValue({});
    vi.spyOn(defaultBffClient, 'create').mockResolvedValue({ id: 'history-1' });
    vi.spyOn(defaultBffClient, 'updateFlagStatus').mockResolvedValue({
      ...aliasFlag,
      status: 'approved',
    });

    await service.applyAlias(aliasFlag, { householdId: 'hh-9', chronicleId: 'chron-9' });

    expect(defaultBffClient.listContributors).toHaveBeenCalledWith('hh-9');
    expect(patch).toHaveBeenCalledWith('contributors', 'contrib-1', {
      displayAlias: { 'chron-1': 'Auntie', 'chron-9': 'Aunt' },
    });
  });

  it('rolls back the contributor and deletes the history entry when the flag write fails', async () => {
    vi.spyOn(defaultBffClient, 'listContributors').mockResolvedValue([
      { id: 'contrib-1', displayAlias: { 'chron-1': 'Auntie' } } as unknown as Contributor,
    ]);
    const patch = vi.spyOn(defaultBffClient, 'patch').mockResolvedValue({});
    vi.spyOn(defaultBffClient, 'create').mockResolvedValue({ id: 'history-1' });
    const remove = vi.spyOn(defaultBffClient, 'delete').mockResolvedValue();
    vi.spyOn(defaultBffClient, 'updateFlagStatus').mockRejectedValue(new Error('write failed'));

    const error = await service.applyAlias(aliasFlag).catch((err: unknown) => err);
    expect(error).toBeInstanceOf(Error);
    expect((error as Error).message).toContain('No changes were kept');
    expect((error as Error).message).not.toContain('write failed');

    expect(remove).toHaveBeenCalledWith('alias-history', 'history-1');
    expect(patch).toHaveBeenLastCalledWith('contributors', 'contrib-1', {
      displayAlias: { 'chron-1': 'Auntie' },
    });
  });

  it('reports a partial rollback failure', async () => {
    vi.spyOn(defaultBffClient, 'listContributors').mockResolvedValue([
      { id: 'contrib-1', displayAlias: { 'chron-1': 'Auntie' } } as unknown as Contributor,
    ]);
    vi.spyOn(defaultBffClient, 'patch').mockResolvedValue({});
    vi.spyOn(defaultBffClient, 'create').mockResolvedValue({ id: 'history-1' });
    vi.spyOn(defaultBffClient, 'delete').mockRejectedValue(new Error('rollback failed'));
    vi.spyOn(defaultBffClient, 'updateFlagStatus').mockRejectedValue(new Error('write failed'));

    await expect(service.applyAlias(aliasFlag)).rejects.toThrow(
      'Some changes could not be rolled back',
    );
  });

  it('rejects when the target chronicle is missing', async () => {
    const list = vi.spyOn(defaultBffClient, 'listContributors').mockResolvedValue([]);
    await expect(service.applyAlias({ ...aliasFlag, chronicleId: undefined })).rejects.toThrow(
      'missing the target chronicle',
    );
    expect(list).not.toHaveBeenCalled();
  });

  it('aborts without writes when the contributor cannot be found', async () => {
    vi.spyOn(defaultBffClient, 'listContributors').mockResolvedValue([]);
    const patch = vi.spyOn(defaultBffClient, 'patch').mockResolvedValue({});
    const create = vi.spyOn(defaultBffClient, 'create').mockResolvedValue({ id: 'history-1' });

    await expect(service.applyAlias(aliasFlag)).rejects.toThrow('Contributor not found');

    expect(patch).not.toHaveBeenCalled();
    expect(create).not.toHaveBeenCalled();
  });

  it('rejects when the request lacks contributor details', async () => {
    const list = vi.spyOn(defaultBffClient, 'listContributors').mockResolvedValue([]);
    await expect(service.applyAlias({ ...aliasFlag, contributorId: undefined })).rejects.toThrow(
      'missing contributor details',
    );
    expect(list).not.toHaveBeenCalled();
  });
});
