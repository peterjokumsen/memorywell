import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter, Router } from '@angular/router';
import { defaultBffClient } from '@memorywell/ts-lib-api-client';
import { AuthService, createSessionResponse, sessionFetch } from '@memorywell/web-lib-auth';
import { vi } from 'vitest';
import { SessionGateComponent } from './session-gate.component';

describe('SessionGateComponent', () => {
  let fixture: ComponentFixture<SessionGateComponent>;
  let auth: AuthService;
  let router: Router;

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [SessionGateComponent],
      providers: [provideRouter([])],
    }).compileComponents();
    auth = TestBed.inject(AuthService);
    router = TestBed.inject(Router);
    fixture = TestBed.createComponent(SessionGateComponent);
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('shows awaiting-invite guidance for unassigned sessions', async () => {
    await auth.loadSession(
      sessionFetch(createSessionResponse({ status: 'unassigned', displayName: 'New Member' })),
    );
    fixture.detectChanges();
    const text = fixture.nativeElement.textContent as string;
    expect(text).toContain('Awaiting a household invitation');
    expect(text).toContain('New Member');
    expect(text).toContain('Check your invitation');
    expect(fixture.nativeElement.querySelector('a[href="/invite"]')).not.toBeNull();
    expect(fixture.nativeElement.querySelector('form')).toBeNull();
  });

  it('prevents an unassigned account from creating a household directly', async () => {
    await auth.loadSession(
      sessionFetch(createSessionResponse({ status: 'unassigned', displayName: 'New Member' })),
    );
    const create = vi.spyOn(defaultBffClient, 'createHousehold');
    fixture.detectChanges();

    fixture.componentInstance.householdName = 'Sneaky Household';
    await fixture.componentInstance.createHousehold();

    expect(create).not.toHaveBeenCalled();
    expect(fixture.componentInstance.message()).toContain('cannot create a household directly');
  });

  it('guides first-run setup with ordered steps', async () => {
    await auth.loadSession(
      sessionFetch(
        createSessionResponse({ status: 'setup_required', canInitializeHousehold: true }),
      ),
    );
    fixture.detectChanges();
    const text = fixture.nativeElement.textContent as string;
    expect(text).toContain('Name your household');
    expect(text).toContain('Invite your Circle of Care');
    expect(text).toContain('This is the family name shown in MemoryWell');
  });

  it('creates the first household for setup_required owners and refreshes session', async () => {
    await auth.loadSession(
      sessionFetch(
        createSessionResponse({ status: 'setup_required', canInitializeHousehold: true }),
      ),
    );
    const create = vi
      .spyOn(defaultBffClient, 'createHousehold')
      .mockResolvedValue({ id: 'h1', name: 'Family' });
    const originalLoad = auth.loadSession.bind(auth);
    const load = vi
      .spyOn(auth, 'loadSession')
      .mockImplementation(() =>
        originalLoad(sessionFetch(createSessionResponse({ role: 'Owner', householdId: 'h1' }))),
      );
    const navigate = vi.spyOn(router, 'navigateByUrl').mockResolvedValue(true);
    fixture.detectChanges();

    fixture.componentInstance.householdName = 'Family';
    await fixture.componentInstance.createHousehold();

    expect(create).toHaveBeenCalledWith('Family');
    expect(load).toHaveBeenCalled();
    expect(auth.currentRole()).toBe('Owner');
    expect(navigate).toHaveBeenCalledWith('/dashboard');
  });

  it('recovers when household creation fails but session is already initialized', async () => {
    await auth.loadSession(
      sessionFetch(
        createSessionResponse({ status: 'setup_required', canInitializeHousehold: true }),
      ),
    );
    vi.spyOn(defaultBffClient, 'createHousehold').mockRejectedValue(new Error('conflict'));
    const originalLoad = auth.loadSession.bind(auth);
    const load = vi
      .spyOn(auth, 'loadSession')
      .mockImplementation(() =>
        originalLoad(sessionFetch(createSessionResponse({ role: 'Owner', householdId: 'h1' }))),
      );
    const navigate = vi.spyOn(router, 'navigateByUrl').mockResolvedValue(true);
    fixture.detectChanges();

    fixture.componentInstance.householdName = 'Family';
    await fixture.componentInstance.createHousehold();

    expect(load).toHaveBeenCalled();
    expect(navigate).toHaveBeenCalledWith('/dashboard');
  });

  it('shows an actionable error when household creation fails without leaking technical details', async () => {
    await auth.loadSession(
      sessionFetch(
        createSessionResponse({ status: 'setup_required', canInitializeHousehold: true }),
      ),
    );
    vi.spyOn(defaultBffClient, 'createHousehold').mockRejectedValue(
      new Error('secret stack trace'),
    );
    fixture.detectChanges();
    fixture.componentInstance.householdName = 'Family';
    await fixture.componentInstance.createHousehold();
    fixture.detectChanges();

    expect(fixture.componentInstance.message()).toBe(
      'We could not create your household. Please try again.',
    );
    expect(fixture.nativeElement.textContent).not.toContain('secret stack trace');
  });

  it('retries a failed session lookup', async () => {
    await auth.loadSession(sessionFetch(503));
    const retry = vi.spyOn(auth, 'loadSession').mockResolvedValue();
    fixture.detectChanges();

    const button = fixture.nativeElement.querySelector('button') as HTMLButtonElement;
    expect(button.textContent).toContain('Retry session');
    expect(fixture.nativeElement.querySelector('a[href="/"]')).not.toBeNull();
    expect(fixture.nativeElement.querySelector('a[href*="/.auth"]')).toBeNull();
    await fixture.componentInstance.retrySession();
    expect(retry).toHaveBeenCalled();
  });

  it('renders fail-closed loading and ready-fallback placeholders', async () => {
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('Checking your session');

    await auth.loadSession(sessionFetch(createSessionResponse({ role: 'Owner' })));
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('Checking your access');
  });
});
