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

  it('shows a warm keepsake hero, how-it-works and privacy explanation to guests', () => {
    const element = fixture.nativeElement as HTMLElement;
    const text = element.textContent as string;
    expect(text).toContain('MemoryWell');
    expect(text).toContain('A family keepsake for every chapter');
    expect(text).toContain('How it works');
    expect(text).toContain('Private by design, shared with care');
    expect(text).toContain('Your family circle only');
    expect(text).toContain('Recipient access remains locked');
    expect(text).toContain('Sign in with Microsoft');
    expect(text).not.toContain('Continue as Dev Owner');
    expect(element.querySelector('a[href="/invite"]')?.textContent).toContain(
      'Have an invitation? Claim it',
    );
    expect(element.querySelectorAll('a[href="/"]')).toHaveLength(1);
    expect(element.querySelector('a[href*="/.auth"]')).toBeNull();
    expect(element.querySelector('.hero-art')?.getAttribute('role')).toBe('img');
    expect(element.querySelector('.hero-art')?.getAttribute('aria-label')).toContain(
      'family scrapbook',
    );
    const svg = element.querySelector('.scrapbook-art');
    expect(svg?.getAttribute('width')).toBe('440');
    expect(svg?.getAttribute('height')).toBe('340');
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

describe('LandingPageComponent layout reservation', () => {
  it('reserves hero action and note space while the session is loading', async () => {
    await TestBed.configureTestingModule({
      imports: [LandingPageComponent],
      providers: [provideRouter([])],
    }).compileComponents();
    const auth = TestBed.inject(AuthService);
    const fixture = TestBed.createComponent(LandingPageComponent);
    fixture.detectChanges();
    let element = fixture.nativeElement as HTMLElement;

    expect(element.querySelectorAll('.hero-action-placeholder')).toHaveLength(2);
    expect(element.querySelector('.hero-note-sizer')?.getAttribute('aria-hidden')).toBe('true');
    expect(element.querySelector('a[href="/"]')).toBeNull();

    await auth.loadSession(sessionFetch(null));
    fixture.detectChanges();
    element = fixture.nativeElement as HTMLElement;

    expect(element.querySelectorAll('.hero-action-placeholder')).toHaveLength(0);
    expect(element.querySelector('a[href="/"]')?.textContent).toContain('Sign in with Microsoft');
  });
});
