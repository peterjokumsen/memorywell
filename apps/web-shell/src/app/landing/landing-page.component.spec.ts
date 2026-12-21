import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import type { Role } from '@memorywell/ts-lib-domain';
import { AuthService } from '@memorywell/web-lib-auth';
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
    fixture = TestBed.createComponent(LandingPageComponent);
    auth = TestBed.inject(AuthService);
    fixture.detectChanges();
  });

  function signInAs(role: Role): HTMLElement {
    auth.setDevIdentity('e2e-user', 'E2E Parent', role);
    fixture.detectChanges();
    return fixture.nativeElement as HTMLElement;
  }

  it('shows sign in options to guests', () => {
    expect((fixture.nativeElement as HTMLElement).textContent).toContain('Sign in with Microsoft');
  });

  for (const role of ['Owner', 'Full Contributor'] as const) {
    it(`lets ${role} open the dashboard and capture`, () => {
      const element = signInAs(role);
      expect(element.querySelector('a[href="/dashboard"]')?.textContent).toContain(
        'Open Dashboard',
      );
      expect(element.querySelector('a[href="/capture"]')?.textContent).toContain(
        'Capture a Memory',
      );
    });
  }

  it('hides capture from Observers', () => {
    const element = signInAs('Observer');
    expect(element.querySelector('a[href="/dashboard"]')).not.toBeNull();
    expect(element.querySelector('a[href="/capture"]')).toBeNull();
  });

  it('points locked Recipients to the locked view', () => {
    const element = signInAs('Recipient');
    expect(element.querySelector('a[href="/locked"]')?.textContent).toContain(
      'View chronicle status',
    );
    expect(element.querySelector('a[href="/dashboard"]')).toBeNull();
  });
});
