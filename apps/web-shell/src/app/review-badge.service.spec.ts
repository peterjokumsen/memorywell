import { TestBed } from '@angular/core/testing';
import { defaultBffClient } from '@memorywell/ts-lib-api-client';
import type { ReviewFlag } from '@memorywell/ts-lib-domain';
import {
  AuthService,
  SessionContextService,
  createSessionResponse,
  sessionFetch,
} from '@memorywell/web-lib-auth';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { ReviewBadgeService } from './review-badge.service';

const pendingFlag = {
  id: 'f1',
  status: 'pending',
} as ReviewFlag;

const approvedFlag = {
  id: 'f2',
  status: 'approved',
} as ReviewFlag;

describe('ReviewBadgeService', () => {
  let service: ReviewBadgeService;
  let auth: AuthService;
  let session: SessionContextService;

  beforeEach(() => {
    TestBed.configureTestingModule({});
    service = TestBed.inject(ReviewBadgeService);
    auth = TestBed.inject(AuthService);
    session = TestBed.inject(SessionContextService);
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('loads the pending review count for an owner in the active household', async () => {
    const listFlags = vi
      .spyOn(defaultBffClient, 'listFlags')
      .mockResolvedValue([pendingFlag, approvedFlag]);
    await auth.loadSession(
      sessionFetch(createSessionResponse({ role: 'Owner', householdId: 'h2' })),
    );

    await service.refresh();

    expect(listFlags).toHaveBeenCalledWith('h2');
    expect(service.pendingCount()).toBe(1);
  });

  it.each(['Full Contributor', 'Observer'] as const)(
    'does not query or expose a badge to %s users',
    async (role) => {
      const listFlags = vi.spyOn(defaultBffClient, 'listFlags');
      await auth.loadSession(sessionFetch(createSessionResponse({ role, householdId: 'h1' })));

      await service.refresh();

      expect(listFlags).not.toHaveBeenCalled();
      expect(service.pendingCount()).toBe(0);
    },
  );

  it('clears the count when the owner signs out or loses the household', async () => {
    vi.spyOn(defaultBffClient, 'listFlags').mockResolvedValue([pendingFlag]);
    await auth.loadSession(sessionFetch(createSessionResponse({ role: 'Owner' })));
    await service.refresh();
    expect(service.pendingCount()).toBe(1);

    session.selectHousehold(null);
    await service.refresh();
    expect(service.pendingCount()).toBe(0);
  });

  it('ignores a stale response from a previous household', async () => {
    let resolveFirst: (flags: ReviewFlag[]) => void = () => undefined;
    const first = new Promise<ReviewFlag[]>((resolve) => {
      resolveFirst = resolve;
    });
    const listFlags = vi
      .spyOn(defaultBffClient, 'listFlags')
      .mockImplementationOnce(() => first)
      .mockResolvedValueOnce([]);
    await auth.loadSession(
      sessionFetch(
        createSessionResponse({
          status: 'ready',
          memberships: [
            { householdId: 'h1', contributorId: 'c1', role: 'Owner' },
            { householdId: 'h2', contributorId: 'c2', role: 'Owner' },
          ],
        }),
      ),
    );
    session.selectHousehold('h1');

    const stale = service.refresh('ready', true, 'h1');
    session.selectHousehold('h2');
    const current = service.refresh('ready', true, 'h2');
    await current;
    resolveFirst([pendingFlag]);
    await stale;

    expect(listFlags).toHaveBeenCalledTimes(2);
    expect(service.pendingCount()).toBe(0);
  });

  it('clears the badge on a flag request failure without leaking errors', async () => {
    vi.spyOn(defaultBffClient, 'listFlags').mockResolvedValue([pendingFlag]);
    await auth.loadSession(sessionFetch(createSessionResponse({ role: 'Owner' })));
    await service.refresh();
    expect(service.pendingCount()).toBe(1);

    vi.spyOn(defaultBffClient, 'listFlags').mockRejectedValue(new Error('boom'));
    await expect(service.refresh()).resolves.toBeUndefined();
    expect(service.pendingCount()).toBe(0);
  });
});
