import { TestBed } from '@angular/core/testing';
import { provideRouter, Router } from '@angular/router';
import {
  ApiError,
  defaultBffClient,
  friendlyMessageForStatus,
} from '@memorywell/ts-lib-api-client';
import {
  AuthService,
  createSessionResponse,
  SessionContextService,
  sessionFetch,
} from '@memorywell/web-lib-auth';
import { vi } from 'vitest';
import { InviteClaimComponent } from './invite-claim.component';

describe('InviteClaimComponent', () => {
  let auth: AuthService;
  let session: SessionContextService;
  let router: Router;

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [InviteClaimComponent],
      providers: [provideRouter([])],
    }).compileComponents();
    auth = TestBed.inject(AuthService);
    session = TestBed.inject(SessionContextService);
    router = TestBed.inject(Router);
    await auth.loadSession(
      sessionFetch(createSessionResponse({ status: 'unassigned', userId: 'invitee-1' })),
    );
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('asks signed-out visitors to sign in preserving the return path', async () => {
    await auth.loadSession(sessionFetch(null));
    const fixture = TestBed.createComponent(InviteClaimComponent);
    fixture.detectChanges();
    const element = fixture.nativeElement as HTMLElement;

    expect(element.textContent).toContain('Sign in to claim your invitation');
    expect(element.querySelector('form')).toBeNull();
    const signIn = element.querySelector('a[href="/"]') as HTMLAnchorElement | null;
    expect(signIn?.textContent).toContain('Sign in with Microsoft');
    expect(element.querySelector('a[href*="/.auth"]')).toBeNull();
    expect(signIn?.getAttribute('href')).not.toContain('/.auth');
  });

  it('shows a retryable session error state', async () => {
    await auth.loadSession(sessionFetch(503));
    const retry = vi.spyOn(auth, 'loadSession').mockResolvedValue();
    const fixture = TestBed.createComponent(InviteClaimComponent);
    fixture.detectChanges();
    const element = fixture.nativeElement as HTMLElement;

    expect(element.textContent).toContain('Session unavailable');
    const button = element.querySelector('button') as HTMLButtonElement;
    button.click();
    expect(retry).toHaveBeenCalled();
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
      'This invitation was already claimed or conflicts with an existing alias. Ask the household owner for a new invitation if you still need access.',
    );
    expect(comp.statusMessage()).not.toMatch(/BFF request failed|409|\/api\/invites/);
  });

  it('refreshes session, selects the granted household, and continues to dashboard', async () => {
    const claim = vi.spyOn(defaultBffClient, 'claimInvite').mockResolvedValue({
      id: 'invite-1',
      householdId: 'h2',
      role: 'Full Contributor',
      canonicalRelation: 'Cousin',
      status: 'claimed',
    });
    const originalLoad = auth.loadSession.bind(auth);
    const refresh = vi.spyOn(auth, 'loadSession').mockImplementation(() =>
      originalLoad(
        sessionFetch(
          createSessionResponse({
            status: 'ready',
            userId: 'invitee-1',
            memberships: [
              { householdId: 'h1', contributorId: 'c1', role: 'Observer' },
              { householdId: 'h2', contributorId: 'c2', role: 'Full Contributor' },
            ],
          }),
        ),
      ),
    );
    const navigate = vi.spyOn(router, 'navigateByUrl').mockResolvedValue(true);
    const fixture = TestBed.createComponent(InviteClaimComponent);
    const comp = fixture.componentInstance;
    comp.code = 'FAMILY-123';
    comp.displayAlias = 'Nana';

    await comp.claim();

    expect(claim).toHaveBeenCalledWith('FAMILY-123', 'Nana');
    expect(refresh).toHaveBeenCalled();
    expect(comp.code).toBe('');
    expect(session.activeHouseholdId()).toBe('h2');
    expect(auth.currentRole()).toBe('Full Contributor');
    expect(comp.statusTone()).toBe('success');
    expect(comp.statusMessage()).toContain('Invite claimed');
    expect(navigate).toHaveBeenCalledWith('/dashboard');
  });

  it('does not assume access when session refresh fails after claim', async () => {
    vi.spyOn(defaultBffClient, 'claimInvite').mockResolvedValue({
      id: 'invite-1',
      householdId: 'h2',
      role: 'Full Contributor',
      canonicalRelation: 'Cousin',
      status: 'claimed',
    });
    const originalLoad = auth.loadSession.bind(auth);
    vi.spyOn(auth, 'loadSession').mockImplementation(() => originalLoad(sessionFetch(503)));
    const navigate = vi.spyOn(router, 'navigateByUrl').mockResolvedValue(true);
    const fixture = TestBed.createComponent(InviteClaimComponent);
    const comp = fixture.componentInstance;
    comp.code = 'FAMILY-123';
    comp.displayAlias = 'Nana';

    await comp.claim();

    expect(auth.state()).toBe('error');
    expect(session.activeHouseholdId()).toBeNull();
    expect(navigate).not.toHaveBeenCalled();
    expect(comp.statusTone()).toBe('error');
    expect(comp.statusMessage()).toContain('could not refresh your session');
    expect(comp.pendingClaim()).toMatchObject({ householdId: 'h2' });
  });

  it('keeps a pending claim until the exact household membership confirms and retries without replaying the invite', async () => {
    const claim = vi.spyOn(defaultBffClient, 'claimInvite').mockResolvedValue({
      id: 'invite-1',
      householdId: 'h2',
      role: 'Full Contributor',
      canonicalRelation: 'Cousin',
      status: 'claimed',
    });
    const originalLoad = auth.loadSession.bind(auth);
    let refreshed = createSessionResponse({
      status: 'ready',
      userId: 'invitee-1',
      memberships: [{ householdId: 'h1', contributorId: 'c1', role: 'Observer' }],
    });
    const load = vi
      .spyOn(auth, 'loadSession')
      .mockImplementation(() => originalLoad(sessionFetch(refreshed)));
    const navigate = vi.spyOn(router, 'navigateByUrl').mockResolvedValue(true);
    const fixture = TestBed.createComponent(InviteClaimComponent);
    const comp = fixture.componentInstance;
    comp.code = 'FAMILY-123';
    comp.displayAlias = 'Nana';

    await comp.claim();
    fixture.detectChanges();

    const element = fixture.nativeElement as HTMLElement;
    expect(comp.statusTone()).toBe('error');
    expect(comp.statusMessage()).toContain('could not confirm access');
    expect(comp.pendingClaim()).toMatchObject({ householdId: 'h2' });
    expect(element.querySelector('form')).toBeNull();
    expect(element.textContent).toContain('Retry session');
    expect(navigate).not.toHaveBeenCalled();
    expect(load).toHaveBeenCalledTimes(1);

    refreshed = createSessionResponse({
      status: 'ready',
      userId: 'invitee-1',
      memberships: [
        { householdId: 'h1', contributorId: 'c1', role: 'Observer' },
        { householdId: 'h2', contributorId: 'c2', role: 'Full Contributor' },
      ],
    });

    await comp.retrySession();

    expect(claim).toHaveBeenCalledTimes(1);
    expect(load).toHaveBeenCalledTimes(2);
    expect(comp.pendingClaim()).toBeNull();
    expect(session.activeHouseholdId()).toBe('h2');
    expect(auth.currentRole()).toBe('Full Contributor');
    expect(comp.statusTone()).toBe('success');
    expect(navigate).toHaveBeenCalledTimes(1);
    expect(navigate).toHaveBeenCalledWith('/dashboard');
  });

  it('clears pending claim confirmation when the verified account changes', async () => {
    const claim = vi.spyOn(defaultBffClient, 'claimInvite').mockResolvedValue({
      id: 'invite-1',
      householdId: 'h2',
      role: 'Full Contributor',
      canonicalRelation: 'Cousin',
      status: 'claimed',
    });
    const originalLoad = auth.loadSession.bind(auth);
    let refreshedUserId = 'invitee-1';
    let firstLoad = true;
    vi.spyOn(auth, 'loadSession').mockImplementation(() => {
      if (firstLoad) {
        firstLoad = false;
        return originalLoad(sessionFetch(503));
      }
      return originalLoad(
        sessionFetch(
          createSessionResponse({
            status: 'ready',
            userId: refreshedUserId,
            memberships: [
              { householdId: 'h1', contributorId: 'c1', role: 'Observer' },
              { householdId: 'h2', contributorId: 'c2', role: 'Full Contributor' },
            ],
          }),
        ),
      );
    });
    const navigate = vi.spyOn(router, 'navigateByUrl').mockResolvedValue(true);
    const fixture = TestBed.createComponent(InviteClaimComponent);
    const comp = fixture.componentInstance;
    comp.code = 'FAMILY-123';
    comp.displayAlias = 'Nana';

    await comp.claim();
    expect(comp.pendingClaim()).not.toBeNull();
    expect(navigate).not.toHaveBeenCalled();

    refreshedUserId = 'different-account';
    await comp.retrySession();
    fixture.detectChanges();

    expect(claim).toHaveBeenCalledTimes(1);
    expect(comp.pendingClaim()).toBeNull();
    expect(navigate).not.toHaveBeenCalled();
    expect(comp.statusMessage()).toContain('signed-in account changed');
  });

  it('does not confirm a refreshed household whose membership does not match the claimed invite', async () => {
    const claim = vi.spyOn(defaultBffClient, 'claimInvite').mockResolvedValue({
      id: 'invite-1',
      householdId: 'h2',
      contributorId: 'expected-contributor',
      role: 'Full Contributor',
      canonicalRelation: 'Cousin',
      status: 'claimed',
    });
    const originalLoad = auth.loadSession.bind(auth);
    vi.spyOn(auth, 'loadSession').mockImplementation(() =>
      originalLoad(
        sessionFetch(
          createSessionResponse({
            status: 'ready',
            userId: 'invitee-1',
            memberships: [{ householdId: 'h2', contributorId: 'other', role: 'Full Contributor' }],
          }),
        ),
      ),
    );
    const navigate = vi.spyOn(router, 'navigateByUrl').mockResolvedValue(true);
    const fixture = TestBed.createComponent(InviteClaimComponent);
    const comp = fixture.componentInstance;
    comp.code = 'FAMILY-123';
    comp.displayAlias = 'Nana';

    await comp.claim();

    expect(comp.pendingClaim()).toMatchObject({ householdId: 'h2' });
    expect(comp.statusTone()).toBe('error');
    expect(navigate).not.toHaveBeenCalled();

    await comp.claim();
    expect(claim).toHaveBeenCalledTimes(1);
  });

  it.each([
    [400, 'Some invitation details are missing or look invalid.'],
    [401, 'Your session expired before the invitation could be claimed.'],
    [403, 'This account does not have permission to claim this invitation.'],
    [404, 'We could not find an invitation with that code.'],
    [410, 'This invitation has expired or was revoked.'],
    [429, 'Too many claim attempts.'],
  ])('shows actionable claim copy for HTTP %i', async (status, expected) => {
    vi.spyOn(defaultBffClient, 'claimInvite').mockRejectedValue(
      new ApiError(status, friendlyMessageForStatus(status), undefined, {
        path: '/api/invites/claim',
        technicalMessage: `BFF request failed (${status}): /api/invites/claim`,
      }),
    );
    const fixture = TestBed.createComponent(InviteClaimComponent);
    const comp = fixture.componentInstance;
    comp.code = 'FAMILY-SECRET-123';
    comp.displayAlias = 'Nana';

    await comp.claim();

    expect(comp.statusTone()).toBe('error');
    expect(comp.statusMessage()).toContain(expected);
    expect(comp.statusMessage()).not.toContain('FAMILY-SECRET-123');
    expect(comp.requiresSignIn()).toBe(status === 401);
  });

  it('explains the claim journey and accessible field guidance', () => {
    const fixture = TestBed.createComponent(InviteClaimComponent);
    fixture.detectChanges();
    const element = fixture.nativeElement as HTMLElement;
    const text = element.textContent as string;
    expect(element.querySelector('[aria-label="How claiming works"]')).not.toBeNull();
    expect(text).toContain('Enter your invitation code');
    expect(text).toContain('Ask the household owner for your one-time code');
    expect(text).toContain('This is how your name appears on memories');
    expect(
      element.querySelector('label[for]') ?? element.querySelector('mat-label'),
    ).not.toBeNull();
  });

  it('renders the checking-session loading state', async () => {
    let resolveLoad: (response: Response) => void = () => undefined;
    const pending = new Promise<Response>((resolve) => {
      resolveLoad = resolve;
    });
    const loading = auth.loadSession(() => pending);
    const fixture = TestBed.createComponent(InviteClaimComponent);
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('Checking your session');
    resolveLoad(
      new Response(
        JSON.stringify(createSessionResponse({ status: 'unassigned', userId: 'invitee-1' })),
        { status: 200, headers: { 'Content-Type': 'application/json' } },
      ),
    );
    await loading;
  });

  it('offers sign-in recovery after a 401 claim response', async () => {
    vi.spyOn(defaultBffClient, 'claimInvite').mockRejectedValue(
      new ApiError(401, friendlyMessageForStatus(401), undefined, {
        path: '/api/invites/claim',
        technicalMessage: 'BFF request failed (401): /api/invites/claim',
      }),
    );
    const fixture = TestBed.createComponent(InviteClaimComponent);
    const comp = fixture.componentInstance;
    comp.code = 'FAMILY-123';
    comp.displayAlias = 'Nana';
    await comp.claim();
    fixture.detectChanges();
    const link = fixture.nativeElement.querySelector(
      '.invite-recovery a',
    ) as HTMLAnchorElement | null;
    expect(link?.textContent).toContain('Sign in again');
    expect(link?.getAttribute('href')).toBe('/');
    expect(link?.getAttribute('href')).not.toContain('/.auth');
  });

  it('shows a sign-in action when a pending claim session is signed out', async () => {
    vi.spyOn(defaultBffClient, 'claimInvite').mockResolvedValue({
      id: 'invite-1',
      householdId: 'h2',
      role: 'Full Contributor',
      canonicalRelation: 'Cousin',
      status: 'claimed',
    });
    const originalLoad = auth.loadSession.bind(auth);
    vi.spyOn(auth, 'loadSession').mockImplementation(() => originalLoad(sessionFetch(503)));
    const fixture = TestBed.createComponent(InviteClaimComponent);
    const comp = fixture.componentInstance;
    comp.code = 'FAMILY-123';
    comp.displayAlias = 'Nana';
    await comp.claim();
    auth.signOut();
    fixture.detectChanges();
    const text = fixture.nativeElement.textContent as string;
    expect(text).toContain('Confirm household access');
    expect(fixture.nativeElement.querySelector('a[href="/"]')).not.toBeNull();
    expect(fixture.nativeElement.querySelector('a[href*="/.auth"]')).toBeNull();
  });

  it('reports a claimed invite without a household id without replaying the invite', async () => {
    const claim = vi.spyOn(defaultBffClient, 'claimInvite').mockResolvedValue({
      id: 'invite-1',
      householdId: '',
      role: 'Full Contributor',
      canonicalRelation: 'Cousin',
      status: 'claimed',
    });
    const fixture = TestBed.createComponent(InviteClaimComponent);
    const comp = fixture.componentInstance;
    comp.code = 'FAMILY-123';
    comp.displayAlias = 'Nana';
    await comp.claim();
    expect(comp.statusMessage()).toContain('no household was returned');
    expect(claim).toHaveBeenCalledTimes(1);
    expect(comp.pendingClaim()).toBeNull();
  });

  it('uses a friendly fallback for an unexpected claim status', async () => {
    vi.spyOn(defaultBffClient, 'claimInvite').mockRejectedValue(
      new ApiError(503, friendlyMessageForStatus(503), undefined, {
        path: '/api/invites/claim',
        technicalMessage: 'BFF request failed (503): /api/invites/claim',
      }),
    );
    const fixture = TestBed.createComponent(InviteClaimComponent);
    const comp = fixture.componentInstance;
    comp.code = 'FAMILY-123';
    comp.displayAlias = 'Nana';
    await comp.claim();
    expect(comp.statusMessage()).toBe(
      'Something went wrong on our end. Please try again in a moment.',
    );
  });

  it('maps plain status objects and unknown errors without throwing', async () => {
    const claim = vi
      .spyOn(defaultBffClient, 'claimInvite')
      .mockRejectedValueOnce({ status: 410 })
      .mockRejectedValueOnce('unexpected failure');
    const fixture = TestBed.createComponent(InviteClaimComponent);
    const comp = fixture.componentInstance;
    comp.code = 'FAMILY-123';
    comp.displayAlias = 'Nana';
    await comp.claim();
    expect(comp.statusMessage()).toContain('expired or was revoked');
    await comp.claim();
    expect(comp.statusMessage()).toBe(
      'We could not claim this invite. Please check the code and try again.',
    );
    expect(claim).toHaveBeenCalledTimes(2);
  });

  it('requires authentication before calling the claim endpoint', async () => {
    await auth.loadSession(sessionFetch(null));
    const claim = vi.spyOn(defaultBffClient, 'claimInvite');
    const fixture = TestBed.createComponent(InviteClaimComponent);
    const comp = fixture.componentInstance;
    comp.code = 'FAMILY-123';
    comp.displayAlias = 'Nana';
    await comp.claim();
    expect(claim).not.toHaveBeenCalled();
    expect(comp.statusMessage()).toBe('Sign in before claiming an invitation.');
  });

  it('handles a claim response when no principal is available for confirmation', async () => {
    vi.spyOn(defaultBffClient, 'claimInvite').mockResolvedValue({
      id: 'invite-1',
      householdId: 'h2',
      role: 'Full Contributor',
      canonicalRelation: 'Cousin',
      status: 'claimed',
    });
    vi.spyOn(auth, 'isAuthenticated').mockReturnValue(true);
    auth.signOut();
    const fixture = TestBed.createComponent(InviteClaimComponent);
    const comp = fixture.componentInstance;
    comp.code = 'FAMILY-123';
    comp.displayAlias = 'Nana';
    await comp.claim();
    expect(comp.statusMessage()).toContain('could not verify your account');
  });

  it('wires the pending Retry session button and clears pending on account change', async () => {
    vi.spyOn(defaultBffClient, 'claimInvite').mockResolvedValue({
      id: 'invite-1',
      householdId: 'h2',
      role: 'Full Contributor',
      canonicalRelation: 'Cousin',
      status: 'claimed',
    });
    const originalLoad = auth.loadSession.bind(auth);
    vi.spyOn(auth, 'loadSession').mockImplementation(() => originalLoad(sessionFetch(503)));
    const fixture = TestBed.createComponent(InviteClaimComponent);
    const comp = fixture.componentInstance;
    comp.code = 'FAMILY-123';
    comp.displayAlias = 'Nana';
    await comp.claim();
    fixture.detectChanges();
    const retry = vi.spyOn(comp, 'retrySession').mockResolvedValue();
    const button = fixture.nativeElement.querySelector('button') as HTMLButtonElement;
    button.click();
    expect(retry).toHaveBeenCalledTimes(1);

    vi.spyOn(auth, 'loadSession').mockImplementation(() =>
      originalLoad(
        sessionFetch(
          createSessionResponse({
            status: 'ready',
            userId: 'different-account',
            memberships: [{ householdId: 'h2', contributorId: 'c2', role: 'Full Contributor' }],
          }),
        ),
      ),
    );
    await auth.loadSession();
    fixture.detectChanges();
    expect(comp.pendingClaim()).toBeNull();
    expect(comp.statusMessage()).toContain('signed-in account changed');
  });
});
