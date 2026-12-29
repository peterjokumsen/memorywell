import '@angular/compiler';
import { Injector, runInInjectionContext } from '@angular/core';
import { defaultBffClient } from '@memorywell/ts-lib-api-client';
import type { ReviewFlag } from '@memorywell/ts-lib-domain';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { AuthService } from './auth.service';
import { ReviewFlagsService } from './review-flags.service';
import { SessionContextService } from './session-context.service';
import { createSessionResponse, sessionFetch } from './testing';

const pendingFlag = { id: 'f1', status: 'pending' } as ReviewFlag;
const approvedFlag = { id: 'f2', status: 'approved' } as ReviewFlag;

function deferred<T>() {
  let resolve: (value: T) => void = () => undefined;
  const promise = new Promise<T>((res) => {
    resolve = res;
  });
  return { promise, resolve };
}

describe('ReviewFlagsService', () => {
  let service: ReviewFlagsService;
  let auth: AuthService;

  beforeEach(() => {
    auth = new AuthService(new SessionContextService());
    service = runInInjectionContext(
      Injector.create({ providers: [{ provide: AuthService, useValue: auth }] }),
      () => new ReviewFlagsService(),
    );
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  async function signInOwner(householdId = 'h1', userId = 'user-1'): Promise<void> {
    await auth.loadSession(
      sessionFetch(createSessionResponse({ role: 'Owner', householdId, userId })),
    );
  }

  it('deduplicates concurrent badge and dashboard requests by identity/household', async () => {
    await signInOwner();
    const flags = deferred<ReviewFlag[]>();
    const listFlags = vi.spyOn(defaultBffClient, 'listFlags').mockReturnValue(flags.promise);

    const badge = service.pendingCountFor('h1');
    const dashboard = service.pendingCountFor('h1');
    expect(listFlags).toHaveBeenCalledTimes(1);
    expect(listFlags).toHaveBeenCalledWith('h1');

    flags.resolve([pendingFlag, approvedFlag]);
    await expect(Promise.all([badge, dashboard])).resolves.toEqual([1, 1]);
    await expect(service.pendingCountFor('h1')).resolves.toBe(1);
    expect(listFlags).toHaveBeenCalledTimes(1);
  });

  it('does not request flags for non-owners, signed-out principals or missing households', async () => {
    const listFlags = vi.spyOn(defaultBffClient, 'listFlags');

    await auth.loadSession(sessionFetch(null));
    await expect(service.pendingCountFor('h1')).resolves.toBe(0);

    await auth.loadSession(
      sessionFetch(createSessionResponse({ role: 'Observer', householdId: 'h1' })),
    );
    await expect(service.pendingCountFor('h1')).resolves.toBe(0);
    await signInOwner();
    await expect(service.pendingCountFor(null)).resolves.toBe(0);
    expect(listFlags).not.toHaveBeenCalled();
  });

  it('isolates cache entries across households and identities', async () => {
    const listFlags = vi.spyOn(defaultBffClient, 'listFlags').mockResolvedValue([pendingFlag]);
    await signInOwner('h1', 'user-1');
    await service.pendingCountFor('h1');
    await service.pendingCountFor('h2');
    await signInOwner('h1', 'user-2');
    await service.pendingCountFor('h1');

    expect(listFlags).toHaveBeenCalledTimes(3);
    expect(listFlags.mock.calls.map(([household]) => household)).toEqual(['h1', 'h2', 'h1']);
  });

  it('invalidates cached household entries on mutation and bumps the version', async () => {
    const listFlags = vi.spyOn(defaultBffClient, 'listFlags').mockResolvedValue([pendingFlag]);
    await signInOwner();
    await service.pendingCountFor('h1');
    await service.pendingCountFor('h2');
    expect(listFlags).toHaveBeenCalledTimes(2);

    const before = service.invalidationVersion();
    service.invalidate('h1');
    expect(service.invalidationVersion()).toBe(before + 1);
    await service.pendingCountFor('h2');
    expect(listFlags).toHaveBeenCalledTimes(2);
    await service.pendingCountFor('h1');
    expect(listFlags).toHaveBeenCalledTimes(3);

    service.invalidate();
    await service.pendingCountFor('h2');
    expect(listFlags).toHaveBeenCalledTimes(4);
  });

  it('forces a settled refresh, dedupes in-flight force calls and does not cache failures', async () => {
    await signInOwner();
    const listFlags = vi
      .spyOn(defaultBffClient, 'listFlags')
      .mockResolvedValueOnce([pendingFlag])
      .mockRejectedValueOnce(new Error('flags down'))
      .mockResolvedValueOnce([pendingFlag, approvedFlag])
      .mockResolvedValueOnce([pendingFlag]);

    await expect(service.pendingCountFor('h1')).resolves.toBe(1);
    await expect(service.pendingCountFor('h1', { force: true })).rejects.toThrow('flags down');
    await expect(service.pendingCountFor('h1')).resolves.toBe(1);
    await expect(service.pendingCountFor('h1', { force: true })).resolves.toBe(1);
    expect(listFlags).toHaveBeenCalledTimes(4);

    const pending = deferred<ReviewFlag[]>();
    listFlags.mockReturnValue(pending.promise);
    const first = service.pendingCountFor('h1', { force: true });
    const second = service.pendingCountFor('h1', { force: true });
    expect(listFlags).toHaveBeenCalledTimes(5);
    pending.resolve([]);
    await expect(Promise.all([first, second])).resolves.toEqual([0, 0]);
  });

  it('does not let an invalidated in-flight response overwrite a newer request', async () => {
    await signInOwner();
    const first = deferred<ReviewFlag[]>();
    const listFlags = vi
      .spyOn(defaultBffClient, 'listFlags')
      .mockReturnValueOnce(first.promise)
      .mockResolvedValueOnce([pendingFlag, pendingFlag]);

    const stale = service.pendingCountFor('h1');
    service.invalidate('h1');
    const fresh = service.pendingCountFor('h1');
    first.resolve([]);
    await expect(stale).resolves.toBe(0);
    await expect(fresh).resolves.toBe(2);
    expect(listFlags).toHaveBeenCalledTimes(2);
  });
});
