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
    expect(
      element.querySelector('a[href^="/.auth/login/aad?post_login_redirect_uri="]'),
    ).not.toBeNull();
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
      'That change conflicts with existing information. Please refresh and try again.',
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
  });
});
