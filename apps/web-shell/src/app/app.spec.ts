import { Component } from '@angular/core';
import { ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter, Router } from '@angular/router';
import { defaultBffClient } from '@memorywell/ts-lib-api-client';
import type { ReviewFlag, Role } from '@memorywell/ts-lib-domain';
import {
  AuthService,
  createSessionResponse,
  SessionContextService,
  sessionFetch,
} from '@memorywell/web-lib-auth';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { App } from './app';

@Component({ template: '' })
class BlankRouteComponent {}

describe('App (web-shell)', () => {
  let fixture: ComponentFixture<App>;
  let auth: AuthService;
  let session: SessionContextService;

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [App],
      providers: [provideRouter([{ path: '**', component: BlankRouteComponent }])],
    }).compileComponents();
    auth = TestBed.inject(AuthService);
    session = TestBed.inject(SessionContextService);
    fixture = TestBed.createComponent(App);
  });

  async function signIn(role: Role): Promise<void> {
    await auth.loadSession(
      sessionFetch(
        createSessionResponse({
          role,
          userId: 'e2e-user-1',
          displayName: 'E2E Parent',
          householdId: 'household-1',
          contributorId: 'contributor-1',
        }),
      ),
    );
    fixture.detectChanges();
  }

  function navLabels(): string[] {
    return Array.from(
      fixture.nativeElement.querySelectorAll(
        'nav[aria-label="Main navigation"] .nav-list .nav-label',
      ),
      (label: Element) => label.textContent?.trim() ?? '',
    );
  }

  it('creates the shell component', () => {
    fixture.detectChanges();
    expect(fixture.componentInstance).toBeTruthy();
  });

  it('renders MemoryWell brand link', () => {
    fixture.detectChanges();
    const compiled = fixture.nativeElement as HTMLElement;
    expect(compiled.querySelector('.brand')?.textContent).toContain('MemoryWell');
  });

  it('groups account and appearance controls', async () => {
    await signIn('Owner');
    const group = fixture.nativeElement.querySelector(
      '[role="group"][aria-label="Account and appearance"]',
    ) as HTMLElement;
    expect(group).not.toBeNull();
    expect(group.querySelector('button[aria-label="Switch to dark theme"]')).not.toBeNull();
    expect(group.querySelector('.user-badge')?.textContent).toContain('E2E Parent');
  });

  it('shows role-aware navigation for each role', async () => {
    await signIn('Owner');
    expect(navLabels()).toEqual([
      'Dashboard',
      'Timeline',
      'Capture',
      'Connect AI',
      'Review',
      'Admin',
    ]);

    await signIn('Full Contributor');
    expect(navLabels()).toEqual(['Dashboard', 'Timeline', 'Capture', 'Connect AI']);

    await signIn('Observer');
    expect(navLabels()).toEqual(['Dashboard', 'Timeline']);

    await signIn('Recipient');
    expect(fixture.nativeElement.querySelector('nav[aria-label="Main navigation"]')).toBeNull();
  });

  it('shows the active chronicle in the header context', async () => {
    await signIn('Observer');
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
    expect(fixture.nativeElement.querySelector('.chronicle-context')?.textContent).toContain(
      'Mila',
    );
  });

  it('provides a meaningful no-selection context with a dashboard link', async () => {
    await signIn('Observer');
    fixture.detectChanges();

    const context = fixture.nativeElement.querySelector('.chronicle-context') as HTMLElement;
    expect(context.textContent).toContain('No chronicle selected');
    expect(context.querySelector('a[href="/dashboard"]')?.textContent).toContain('Choose');
  });

  it('lets an authorized member switch between known chronicles and ignores unknown ids', async () => {
    await signIn('Owner');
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
    fixture.detectChanges();
    await fixture.whenStable();
    fixture.detectChanges();

    const switcher = fixture.nativeElement.querySelector(
      'button.chronicle-switch',
    ) as HTMLButtonElement | null;
    expect(switcher).not.toBeNull();
    expect(switcher?.getAttribute('aria-label')).toContain('Mila');
    expect(switcher?.getAttribute('aria-label')).toContain('Switch chronicle');

    fixture.componentInstance.selectChronicle('unknown');
    fixture.detectChanges();
    expect(session.activeChronicleId()).toBe('c1');

    fixture.componentInstance.selectChronicle('c2');
    fixture.detectChanges();
    expect(session.activeChronicleId()).toBe('c2');
    expect(fixture.nativeElement.querySelector('.chronicle-context')?.textContent).toContain(
      'Theo',
    );
  });

  it('shows a review badge only for an authorized owner', async () => {
    const listFlags = vi
      .spyOn(defaultBffClient, 'listFlags')
      .mockResolvedValue([{ id: 'f1', status: 'pending' } as ReviewFlag]);
    await signIn('Owner');
    await new Promise((resolve) => setTimeout(resolve));
    fixture.detectChanges();

    const reviewLink = fixture.nativeElement.querySelector(
      'a[href="/review"]',
    ) as HTMLAnchorElement;
    expect(listFlags).toHaveBeenCalledWith('household-1');
    expect(reviewLink.querySelector('.nav-count')?.textContent).toContain('1');

    await signIn('Observer');
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('.nav-count')).toBeNull();
  });

  it('groups account controls with accessible labels and sign out affordance', async () => {
    await signIn('Owner');
    fixture.detectChanges();
    const group = fixture.nativeElement.querySelector(
      '[role="group"][aria-label="Account and appearance"]',
    ) as HTMLElement;
    const signOut = group.querySelector('.sign-out-link') as HTMLAnchorElement;
    expect(signOut.getAttribute('aria-label')).toBe('Sign out');
    expect(signOut.querySelector('svg')?.getAttribute('aria-hidden')).toBe('true');
  });

  it('opens the mobile overflow menu for keyboard users and closes on Escape', async () => {
    await signIn('Owner');
    const toggle = fixture.nativeElement.querySelector(
      'button.nav-more-toggle',
    ) as HTMLButtonElement;
    expect(toggle.getAttribute('aria-expanded')).toBe('false');

    toggle.click();
    fixture.detectChanges();
    expect(toggle.getAttribute('aria-expanded')).toBe('true');
    const panel = fixture.nativeElement.querySelector('#mobile-overflow-menu') as HTMLElement;
    expect(panel.textContent).toContain('Connect AI');
    expect(panel.textContent).toContain('Review');
    expect(panel.textContent).toContain('Admin');

    document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
    fixture.detectChanges();
    expect(toggle.getAttribute('aria-expanded')).toBe('false');
    expect(fixture.nativeElement.querySelector('#mobile-overflow-menu')).toBeNull();
    expect(document.activeElement).toBe(toggle);
  });

  it('closes the overflow menu when clicking outside', async () => {
    await signIn('Owner');
    const toggle = fixture.nativeElement.querySelector(
      'button.nav-more-toggle',
    ) as HTMLButtonElement;
    toggle.click();
    fixture.detectChanges();
    expect(toggle.getAttribute('aria-expanded')).toBe('true');

    document.body.dispatchEvent(new MouseEvent('click', { bubbles: true }));
    fixture.detectChanges();
    expect(toggle.getAttribute('aria-expanded')).toBe('false');
  });

  it('closes the overflow menu when focus leaves the disclosure', async () => {
    await signIn('Owner');
    const toggle = fixture.nativeElement.querySelector(
      'button.nav-more-toggle',
    ) as HTMLButtonElement;
    toggle.click();
    fixture.detectChanges();
    const panel = fixture.nativeElement.querySelector('.nav-overflow') as HTMLElement;
    panel.dispatchEvent(
      new FocusEvent('focusout', { bubbles: true, relatedTarget: document.body }),
    );
    fixture.detectChanges();
    expect(toggle.getAttribute('aria-expanded')).toBe('false');
  });

  it('keeps the overflow menu open when focus moves within it', async () => {
    await signIn('Owner');
    const toggle = fixture.nativeElement.querySelector(
      'button.nav-more-toggle',
    ) as HTMLButtonElement;
    toggle.click();
    fixture.detectChanges();
    const panel = fixture.nativeElement.querySelector('.nav-overflow') as HTMLElement;
    const menuLink = panel.querySelector('#mobile-overflow-menu a') as HTMLElement;
    panel.dispatchEvent(new FocusEvent('focusout', { bubbles: true, relatedTarget: menuLink }));
    fixture.detectChanges();
    expect(toggle.getAttribute('aria-expanded')).toBe('true');
  });

  it('closes the overflow menu when a navigation link is selected', async () => {
    await signIn('Owner');
    const toggle = fixture.nativeElement.querySelector(
      'button.nav-more-toggle',
    ) as HTMLButtonElement;
    toggle.click();
    fixture.detectChanges();
    const primaryLink = fixture.nativeElement.querySelector('.nav-list .nav-link') as HTMLElement;
    primaryLink.click();
    await fixture.whenStable();
    fixture.detectChanges();
    expect(toggle.getAttribute('aria-expanded')).toBe('false');

    toggle.click();
    fixture.detectChanges();
    const overflowLink = fixture.nativeElement.querySelector(
      '#mobile-overflow-menu a',
    ) as HTMLElement;
    overflowLink.click();
    await fixture.whenStable();
    fixture.detectChanges();
    expect(toggle.getAttribute('aria-expanded')).toBe('false');
  });

  it('highlights the More control when the active route is an overflow destination', async () => {
    await signIn('Owner');
    const router = TestBed.inject(Router);
    await router.navigateByUrl('/review');
    await fixture.whenStable();
    fixture.detectChanges();
    const toggle = fixture.nativeElement.querySelector(
      'button.nav-more-toggle',
    ) as HTMLButtonElement;
    expect(toggle.classList.contains('is-active')).toBe(true);
  });

  it('shows unassigned, setup-required, and session-error states without nav', async () => {
    await auth.loadSession(
      sessionFetch(
        createSessionResponse({
          status: 'unassigned',
          userId: 'e2e-user-1',
          displayName: 'E2E Parent',
        }),
      ),
    );
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('Awaiting a household invitation');
    expect(fixture.nativeElement.querySelector('nav[aria-label="Main navigation"]')).toBeNull();
    expect(fixture.nativeElement.querySelector('.user-role')?.textContent).toContain(
      'Awaiting invite',
    );

    await auth.loadSession(
      sessionFetch(
        createSessionResponse({
          status: 'setup_required',
          userId: 'e2e-user-1',
          displayName: 'E2E Parent',
        }),
      ),
    );
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('Set up your household');
    expect(fixture.nativeElement.querySelector('.user-role')?.textContent).toContain(
      'Initial setup',
    );

    await auth.loadSession(sessionFetch(503));
    fixture.detectChanges();
    expect(fixture.nativeElement.textContent).toContain('Session unavailable');
    expect(fixture.nativeElement.querySelector('nav[aria-label="Main navigation"]')).toBeNull();
  });
});
