import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import type { Role } from '@memorywell/ts-lib-domain';
import { AuthService, createSessionResponse, sessionFetch } from '@memorywell/web-lib-auth';
import { beforeEach, describe, expect, it } from 'vitest';
import { LandingPageComponent } from './landing-page.component';

describe('LandingPageComponent', () => {
  let fixture: ComponentFixture<LandingPageComponent>;
  let auth: AuthService;

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [LandingPageComponent],
      providers: [provideRouter([])],
    }).compileComponents();
    auth = TestBed.inject(AuthService);
    await auth.loadSession(sessionFetch(null));
    fixture = TestBed.createComponent(LandingPageComponent);
    fixture.detectChanges();
  });

  async function signInAs(role: Role): Promise<HTMLElement> {
    await auth.loadSession(
      sessionFetch(
        createSessionResponse({
          role,
          userId: 'e2e-user',
          displayName: 'E2E Parent',
          householdId: 'household-1',
          contributorId: 'contributor-1',
        }),
      ),
    );
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
  }

  it('shows sign in options to guests', () => {
    expect((fixture.nativeElement as HTMLElement).textContent).toContain('Sign in with Microsoft');
    expect((fixture.nativeElement as HTMLElement).textContent).not.toContain(
      'Continue as Dev Owner',
    );
  });

  for (const role of ['Owner', 'Full Contributor'] as const) {
    it(`lets ${role} open the dashboard and capture`, async () => {
      const element = await signInAs(role);
      expect(element.querySelector('a[href="/dashboard"]')?.textContent).toContain(
        'Open Dashboard',
      );
      expect(element.querySelector('a[href="/capture"]')?.textContent).toContain(
        'Capture a Memory',
      );
    });
  }

  it('hides capture from Observers', async () => {
    const element = await signInAs('Observer');
    expect(element.querySelector('a[href="/dashboard"]')).not.toBeNull();
    expect(element.querySelector('a[href="/capture"]')).toBeNull();
  });

  it('points locked Recipients to the locked view', async () => {
    const element = await signInAs('Recipient');
    expect(element.querySelector('a[href="/locked"]')?.textContent).toContain(
      'View chronicle status',
    );
    expect(element.querySelector('a[href="/dashboard"]')).toBeNull();
  });
});
