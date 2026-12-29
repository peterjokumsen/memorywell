import { Component, OnDestroy, OnInit, signal } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter, Router } from '@angular/router';
import {
  authGuard,
  AuthService,
  createSessionResponse,
  lockedRecipientGuard,
  ownerGuard,
  SessionContextService,
  sessionFetch,
  type SessionResponse,
} from '@memorywell/web-lib-auth';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { App } from './app';

const pendingDataResolvers: Array<(value: string) => void> = [];

@Component({
  selector: 'mw-test-home',
  standalone: true,
  template: '<p data-home>Public home</p>',
})
class HomeProbeComponent {}

@Component({
  selector: 'mw-test-probe',
  standalone: true,
  template: '<p data-probe>Mounted route {{ instanceId() }} {{ data() }}</p>',
})
class ProtectedProbeComponent implements OnInit, OnDestroy {
  static nextInstance = 0;
  readonly instanceId = signal(++ProtectedProbeComponent.nextInstance);
  readonly data = signal('initial');
  destroyed = false;

  ngOnInit(): void {
    new Promise<string>((resolve) => pendingDataResolvers.push(resolve)).then((value) => {
      this.data.set(value);
    });
  }

  ngOnDestroy(): void {
    this.destroyed = true;
  }
}

function deferredResponse(): {
  promise: Promise<Response>;
  resolve: (response: Response) => void;
} {
  let resolve!: (response: Response) => void;
  const promise = new Promise<Response>((res) => {
    resolve = res;
  });
  return { promise, resolve };
}

function jsonResponse(session: SessionResponse): Response {
  return new Response(JSON.stringify(session), {
    status: 200,
    headers: { 'Content-Type': 'application/json' },
  });
}

describe('App protected route revalidation', () => {
  let fixture: ComponentFixture<App>;
  let auth: AuthService;
  let session: SessionContextService;
  let router: Router;

  beforeEach(async () => {
    pendingDataResolvers.length = 0;
    await TestBed.configureTestingModule({
      imports: [App],
      providers: [
        provideRouter([
          { path: '', component: HomeProbeComponent },
          {
            path: 'locked',
            canActivate: [lockedRecipientGuard],
            component: ProtectedProbeComponent,
          },
          { path: 'dashboard', canActivate: [authGuard], component: ProtectedProbeComponent },
          { path: 'admin', canActivate: [ownerGuard], component: ProtectedProbeComponent },
          { path: 'review', canActivate: [ownerGuard], component: ProtectedProbeComponent },
        ]),
      ],
    }).compileComponents();
    auth = TestBed.inject(AuthService);
    session = TestBed.inject(SessionContextService);
    router = TestBed.inject(Router);
    fixture = TestBed.createComponent(App);
  });

  afterEach(() => {
    fixture.destroy();
    vi.restoreAllMocks();
  });

  async function mountAs(
    role: 'Owner' | 'Full Contributor' | 'Observer' | 'Recipient',
    path: string,
  ) {
    await auth.loadSession(
      sessionFetch(
        createSessionResponse({
          role,
          userId: 'route-user-1',
          displayName: 'Route User',
          householdId: 'h1',
          contributorId: 'c1',
        }),
      ),
    );
    await router.navigateByUrl(path);
    fixture.detectChanges();
    await fixture.whenStable();
    fixture.detectChanges();
    return fixture.nativeElement.querySelector('[data-probe]') as HTMLElement | null;
  }

  it('unmounts an already-mounted protected route during refresh and ignores stale pending data', async () => {
    const mounted = await mountAs('Owner', '/admin');
    expect(mounted).not.toBeNull();
    expect(fixture.nativeElement.textContent).toContain('Mounted route');
    expect(pendingDataResolvers).toHaveLength(1);
    const firstInstance = pendingDataResolvers.length;

    const refresh = deferredResponse();
    const loading = auth.loadSession(vi.fn(() => refresh.promise));
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('[data-probe]')).toBeNull();
    expect(fixture.nativeElement.textContent).toContain('Checking your session');

    refresh.resolve(
      jsonResponse(
        createSessionResponse({
          role: 'Owner',
          userId: 'route-user-1',
          householdId: 'h1',
          contributorId: 'c1',
        }),
      ),
    );
    await loading;
    fixture.detectChanges();
    await fixture.whenStable();
    fixture.detectChanges();

    expect(fixture.nativeElement.querySelector('[data-probe]')).not.toBeNull();
    expect(pendingDataResolvers).toHaveLength(firstInstance + 1);
    pendingDataResolvers[0]('stale-secret');
    await Promise.resolve();
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).not.toContain('stale-secret');
    expect(fixture.nativeElement.textContent).toContain('initial');
  });

  it('shows the session gate while an initial protected navigation waits for the session', async () => {
    const pending = deferredResponse();
    const load = auth.loadSession(vi.fn(() => pending.promise));
    const navigation = router.navigateByUrl('/dashboard');
    fixture.detectChanges();

    expect(fixture.nativeElement.querySelector('[data-probe]')).toBeNull();
    expect(fixture.nativeElement.textContent).toContain('Checking your session');

    pending.resolve(
      jsonResponse(
        createSessionResponse({
          role: 'Owner',
          userId: 'route-user-1',
          householdId: 'h1',
          contributorId: 'c1',
        }),
      ),
    );
    await load;
    await navigation;
    fixture.detectChanges();
    await fixture.whenStable();
    fixture.detectChanges();

    expect(router.url).toBe('/dashboard');
    expect(fixture.nativeElement.querySelector('[data-probe]')).not.toBeNull();
  });

  it.each(['/admin', '/review'] as const)(
    'redirects and replaces mounted %s content on role downgrade',
    async (path) => {
      await mountAs('Owner', path);
      expect(fixture.nativeElement.querySelector('[data-probe]')).not.toBeNull();

      await auth.loadSession(
        sessionFetch(
          createSessionResponse({
            role: 'Full Contributor',
            userId: 'route-user-1',
            householdId: 'h1',
            contributorId: 'c1',
          }),
        ),
      );
      fixture.detectChanges();
      await fixture.whenStable();
      fixture.detectChanges();

      expect(router.url).toBe('/dashboard');
      expect(fixture.nativeElement.textContent).not.toContain('stale-secret');
      expect(fixture.nativeElement.querySelector('[data-probe]')).not.toBeNull();
    },
  );

  it('unmounts protected content immediately on logout and navigates to public home', async () => {
    await mountAs('Owner', '/admin');
    expect(fixture.nativeElement.querySelector('[data-probe]')).not.toBeNull();

    auth.signOut();
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('[data-probe]')).toBeNull();
    await fixture.whenStable();
    fixture.detectChanges();

    expect(router.url).toBe('/');
    expect(fixture.nativeElement.textContent).toContain('Public home');
    expect(fixture.nativeElement.querySelector('[data-probe]')).toBeNull();
  });

  it('reloads mounted content when switching households and redirects on role loss', async () => {
    await auth.loadSession(
      sessionFetch(
        createSessionResponse({
          status: 'ready',
          userId: 'route-user-1',
          memberships: [
            { householdId: 'h1', contributorId: 'c1', role: 'Owner' },
            { householdId: 'h2', contributorId: 'c2', role: 'Owner' },
          ],
        }),
      ),
    );
    await router.navigateByUrl('/admin');
    fixture.detectChanges();
    await fixture.whenStable();
    fixture.detectChanges();
    expect(pendingDataResolvers).toHaveLength(1);
    const firstInstanceText = fixture.nativeElement.textContent as string;

    session.selectHousehold('h2');
    fixture.detectChanges();
    await vi.waitFor(() => expect(pendingDataResolvers).toHaveLength(2));
    await fixture.whenStable();
    fixture.detectChanges();
    expect(router.url).toBe('/admin');
    expect(fixture.nativeElement.textContent).not.toBe(firstInstanceText);

    session.selectHousehold('h1');
    fixture.detectChanges();
    await fixture.whenStable();
    fixture.detectChanges();

    await auth.loadSession(
      sessionFetch(
        createSessionResponse({
          status: 'ready',
          userId: 'route-user-1',
          memberships: [
            { householdId: 'h1', contributorId: 'c1', role: 'Owner' },
            { householdId: 'h2', contributorId: 'c2', role: 'Observer' },
          ],
        }),
      ),
    );
    session.selectHousehold('h2');
    fixture.detectChanges();
    await fixture.whenStable();
    fixture.detectChanges();
    expect(router.url).toBe('/dashboard');
    expect(fixture.nativeElement.querySelector('[data-probe]')).not.toBeNull();
  });

  it('updates chronicle context without remounting the mounted route', async () => {
    await auth.loadSession(
      sessionFetch(
        createSessionResponse({
          status: 'ready',
          role: 'Owner',
          userId: 'route-user-1',
          householdId: 'h1',
          contributorId: 'c1',
        }),
      ),
    );
    session.setChronicles([
      {
        id: 'c1',
        name: 'Mila',
        age: '3 years',
        avatar: '',
        memoryCount: 2,
        lastActivity: 'today',
      },
      {
        id: 'c2',
        name: 'Theo',
        age: '1 year',
        avatar: '',
        memoryCount: 1,
        lastActivity: 'yesterday',
      },
    ]);
    await router.navigateByUrl('/dashboard');
    fixture.detectChanges();
    await fixture.whenStable();
    fixture.detectChanges();
    expect(pendingDataResolvers).toHaveLength(1);

    session.selectChronicle('c2');
    fixture.detectChanges();
    await fixture.whenStable();
    fixture.detectChanges();
    expect(pendingDataResolvers).toHaveLength(1);
    expect(fixture.nativeElement.querySelector('.chronicle-context')?.textContent).toContain(
      'Theo',
    );
  });

  it('keeps the locked-recipient path available and redirects it if the role changes', async () => {
    const mounted = await mountAs('Recipient', '/locked');
    expect(mounted).not.toBeNull();
    expect(router.url).toBe('/locked');

    await auth.loadSession(
      sessionFetch(
        createSessionResponse({
          role: 'Owner',
          userId: 'route-user-1',
          householdId: 'h1',
          contributorId: 'c1',
        }),
      ),
    );
    fixture.detectChanges();
    await fixture.whenStable();
    fixture.detectChanges();

    expect(router.url).toBe('/dashboard');
    expect(fixture.nativeElement.querySelector('[data-probe]')).not.toBeNull();
  });
});
