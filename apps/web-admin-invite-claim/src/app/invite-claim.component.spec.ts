import { TestBed } from '@angular/core/testing';
import {
  ApiError,
  defaultBffClient,
  friendlyMessageForStatus,
} from '@memorywell/ts-lib-api-client';
import { vi } from 'vitest';
import { InviteClaimComponent } from './invite-claim.component';

describe('InviteClaimComponent', () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('validates invite code and alias before claiming', async () => {
    const fixture = TestBed.createComponent(InviteClaimComponent);
    const comp = fixture.componentInstance;
    await comp.claim();
    expect(comp.statusTone()).toBe('error');
  });

  it('shows a friendly API error when claiming an invite fails', async () => {
    vi.spyOn(defaultBffClient, 'claimInvite').mockRejectedValue(
      new ApiError(409, friendlyMessageForStatus(409), undefined, {
        path: '/api/invites/claim',
        technicalMessage: 'BFF request failed (409): /api/invites/claim',
      }),
    );
    const fixture = TestBed.createComponent(InviteClaimComponent);
    const comp = fixture.componentInstance;
    comp.code = 'FAMILY-123';
    comp.displayAlias = 'Nana';
    await comp.claim();
    expect(comp.statusMessage()).toBe(
      'That change conflicts with existing information. Please refresh and try again.',
    );
    expect(comp.statusMessage()).not.toMatch(/BFF request failed|409|\/api\/invites/);
  });
});
