import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import type { Role } from '@memorywell/ts-lib-domain';
import { AuthService, SessionContextService } from '@memorywell/web-lib-auth';
import { beforeEach, describe, expect, it } from 'vitest';
import { App } from './app';

describe('App (web-shell)', () => {
  let fixture: ComponentFixture<App>;
  let auth: AuthService;
  let session: SessionContextService;

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [App],
      providers: [provideRouter([])],
    }).compileComponents();
    auth = TestBed.inject(AuthService);
    session = TestBed.inject(SessionContextService);
    fixture = TestBed.createComponent(App);
  });

  function signIn(role: Role): void {
    auth.setDevIdentity('e2e-user-1', 'E2E Parent', role);
    fixture.detectChanges();
  }

  it('creates the shell component', () => {
    fixture.detectChanges();
    expect(fixture.componentInstance).toBeTruthy();
  });

  it('renders MemoryWell brand link and sign-in state for guests', () => {
    fixture.detectChanges();
    const compiled = fixture.nativeElement as HTMLElement;
    expect(compiled.querySelector('.brand')?.textContent).toContain('MemoryWell');
    expect(compiled.querySelector('.shell-sign-in')?.textContent).toContain('Sign in');
    expect(compiled.querySelector('.chronicle-context')).toBeNull();
    expect(fixture.componentInstance.roleLabel()).toBe('Guest');
    expect(fixture.componentInstance.chronicleName()).toBe('No chronicle selected');
    expect(fixture.componentInstance.themeActionLabel()).toBe('Switch to dark theme');
  });

  it('renders user controls, active chronicle and theme toggle when signed in', () => {
    signIn('Owner');
    const compiled = fixture.nativeElement as HTMLElement;
    expect(compiled.querySelector('.chronicle-context')?.textContent).toContain(
      'No chronicle selected',
    );
    expect(compiled.querySelector('.user-badge')?.textContent).toContain('E2E Parent');
    expect(compiled.querySelector('.user-badge')?.textContent).toContain('Owner');
    expect(compiled.querySelector('.shell-sign-in')).toBeNull();

    session.setChronicles([
      {
        id: 'c1',
        name: 'Mila',
        age: '3 years',
        avatar: '',
        memoryCount: 2,
        lastActivity: 'today',
      },
    ]);
    fixture.detectChanges();
    expect(compiled.querySelector('.chronicle-context')?.textContent).toContain('Mila');

    const themeButton = compiled.querySelector('button.shell-icon-button') as HTMLButtonElement;
    expect(themeButton.getAttribute('aria-label')).toBe('Switch to dark theme');
    themeButton.click();
    fixture.detectChanges();
    expect(fixture.componentInstance.session.theme()).toBe('dark');
    expect(themeButton.getAttribute('aria-label')).toBe('Switch to light theme');
  });
});
