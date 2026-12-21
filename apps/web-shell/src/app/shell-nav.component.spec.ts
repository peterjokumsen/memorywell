import { Component } from '@angular/core';
import { type ComponentFixture, TestBed } from '@angular/core/testing';
import { provideRouter } from '@angular/router';
import type { Role } from '@memorywell/ts-lib-domain';
import { AuthService } from '@memorywell/web-lib-auth';
import { beforeEach, describe, expect, it } from 'vitest';
import { NAV_ICON_PATHS } from './navigation';
import { ShellNavComponent } from './shell-nav.component';

@Component({ template: '' })
class BlankRouteComponent {}

describe('ShellNavComponent', () => {
  let fixture: ComponentFixture<ShellNavComponent>;
  let auth: AuthService;

  beforeEach(async () => {
    await TestBed.configureTestingModule({
      imports: [ShellNavComponent],
      providers: [provideRouter([{ path: '**', component: BlankRouteComponent }])],
    }).compileComponents();
    auth = TestBed.inject(AuthService);
    fixture = TestBed.createComponent(ShellNavComponent);
  });

  function signIn(role: Role): void {
    auth.setDevIdentity('e2e-user-1', 'E2E Parent', role);
    fixture.detectChanges();
  }

  function navLabels(selector = '.nav-list .nav-label'): string[] {
    return Array.from(
      fixture.nativeElement.querySelectorAll(selector),
      (label: Element) => label.textContent?.trim() ?? '',
    );
  }

  it('renders no navigation and ignores shortcuts for guests', () => {
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('nav[aria-label="Main navigation"]')).toBeNull();

    const escape = new KeyboardEvent('keydown', { key: 'Escape', cancelable: true });
    fixture.componentInstance.onEscape(escape);
    expect(escape.defaultPrevented).toBe(false);
    fixture.componentInstance.closeMenu();
    expect(fixture.componentInstance.menuOpen()).toBe(false);

    const arrow = new KeyboardEvent('keydown', { key: 'ArrowDown', cancelable: true });
    fixture.componentInstance.onArrow(arrow, 1);
    expect(arrow.defaultPrevented).toBe(false);
  });

  it('renders no navigation for locked recipients', () => {
    signIn('Recipient');
    expect(fixture.nativeElement.querySelector('nav[aria-label="Main navigation"]')).toBeNull();
  });

  it('renders role-aware navigation for owners and exposes icons', () => {
    signIn('Owner');
    expect(navLabels()).toEqual([
      'Dashboard',
      'Timeline',
      'Capture',
      'Prompter',
      'Review',
      'Admin',
    ]);
    expect(
      fixture.nativeElement.querySelectorAll('nav[aria-label="Main navigation"] .nav-link'),
    ).toHaveLength(6);
    expect(fixture.nativeElement.querySelectorAll('button.nav-more-button')).toHaveLength(1);
    expect(fixture.componentInstance.iconPath('dashboard')).toEqual(NAV_ICON_PATHS.dashboard);
  });

  it('renders contributor navigation with overflow items', () => {
    signIn('Full Contributor');
    expect(navLabels()).toEqual(['Dashboard', 'Timeline', 'Capture', 'Prompter']);
    expect(fixture.componentInstance.overflowItems().map((item) => item.label)).toEqual([
      'Prompter',
    ]);
  });

  it('renders read-only navigation for observers without overflow', () => {
    signIn('Observer');
    expect(navLabels()).toEqual(['Dashboard', 'Timeline']);
    expect(fixture.componentInstance.overflowItems()).toEqual([]);
    expect(fixture.nativeElement.querySelector('button.nav-more-button')).toBeNull();
  });

  it('opens the overflow menu and closes it with the toggle', async () => {
    signIn('Owner');
    const toggle = fixture.nativeElement.querySelector(
      'button.nav-more-button',
    ) as HTMLButtonElement;
    expect(toggle.getAttribute('aria-expanded')).toBe('false');
    expect(fixture.nativeElement.querySelector('#shell-overflow-menu')).toBeNull();

    toggle.click();
    fixture.detectChanges();
    await fixture.whenStable();
    fixture.detectChanges();
    expect(toggle.getAttribute('aria-expanded')).toBe('true');
    const panel = fixture.nativeElement.querySelector('#shell-overflow-menu') as HTMLElement;
    expect(panel.textContent).toContain('Prompter');
    expect(panel.textContent).toContain('Review');
    expect(panel.textContent).toContain('Admin');
    expect(document.activeElement).toBe(panel.querySelector('a'));

    toggle.click();
    fixture.detectChanges();
    expect(toggle.getAttribute('aria-expanded')).toBe('false');
    expect(fixture.nativeElement.querySelector('#shell-overflow-menu')).toBeNull();
  });

  it('navigates overflow items with arrow keys, wrapping at both ends', async () => {
    signIn('Owner');
    const toggle = fixture.nativeElement.querySelector(
      'button.nav-more-button',
    ) as HTMLButtonElement;
    toggle.click();
    fixture.detectChanges();
    await fixture.whenStable();
    fixture.detectChanges();

    const panel = fixture.nativeElement.querySelector('#shell-overflow-menu') as HTMLElement;
    const items = Array.from(panel.querySelectorAll<HTMLAnchorElement>('a'));
    expect(items).toHaveLength(3);
    items[0]?.focus();

    const down = new KeyboardEvent('keydown', { key: 'ArrowDown', cancelable: true });
    fixture.componentInstance.onArrow(down, 1);
    expect(down.defaultPrevented).toBe(true);
    expect(document.activeElement).toBe(items[1]);

    const up = new KeyboardEvent('keydown', { key: 'ArrowUp', cancelable: true });
    fixture.componentInstance.onArrow(up, -1);
    fixture.componentInstance.onArrow(up, -1);
    expect(up.defaultPrevented).toBe(true);
    expect(document.activeElement).toBe(items[2]);
  });

  it('ignores arrow keys when the overflow panel has no items yet', () => {
    signIn('Owner');
    fixture.componentInstance.menuOpen.set(true);
    const arrow = new KeyboardEvent('keydown', { key: 'ArrowDown', cancelable: true });
    fixture.componentInstance.onArrow(arrow, 1);
    expect(arrow.defaultPrevented).toBe(false);
    fixture.componentInstance.closeMenu();
  });

  it('closes the overflow menu on Escape and returns focus to the toggle', async () => {
    signIn('Owner');
    const toggle = fixture.nativeElement.querySelector(
      'button.nav-more-button',
    ) as HTMLButtonElement;
    toggle.click();
    fixture.detectChanges();
    await fixture.whenStable();
    fixture.detectChanges();

    const escape = new KeyboardEvent('keydown', { key: 'Escape', cancelable: true });
    document.dispatchEvent(escape);
    fixture.detectChanges();
    await fixture.whenStable();
    fixture.detectChanges();

    expect(escape.defaultPrevented).toBe(true);
    expect(fixture.componentInstance.menuOpen()).toBe(false);
    expect(fixture.nativeElement.querySelector('#shell-overflow-menu')).toBeNull();
    expect(document.activeElement).toBe(toggle);
  });

  it('closes the overflow menu from the backdrop with focus return', async () => {
    signIn('Owner');
    const toggle = fixture.nativeElement.querySelector(
      'button.nav-more-button',
    ) as HTMLButtonElement;
    toggle.click();
    fixture.detectChanges();
    await fixture.whenStable();
    fixture.detectChanges();

    const backdrop = fixture.nativeElement.querySelector(
      '.nav-overflow-backdrop',
    ) as HTMLButtonElement;
    expect(backdrop).not.toBeNull();
    backdrop.click();
    fixture.detectChanges();
    await fixture.whenStable();
    fixture.detectChanges();

    expect(fixture.componentInstance.menuOpen()).toBe(false);
    expect(document.activeElement).toBe(toggle);
  });

  it('closes the overflow menu when an overflow link is selected', async () => {
    signIn('Owner');
    const toggle = fixture.nativeElement.querySelector(
      'button.nav-more-button',
    ) as HTMLButtonElement;
    toggle.click();
    fixture.detectChanges();
    await fixture.whenStable();
    fixture.detectChanges();

    const link = fixture.nativeElement.querySelector('#shell-overflow-menu a') as HTMLAnchorElement;
    link.click();
    await fixture.whenStable();
    fixture.detectChanges();
    expect(fixture.componentInstance.menuOpen()).toBe(false);
    expect(fixture.nativeElement.querySelector('#shell-overflow-menu')).toBeNull();
  });

  it('closes the overflow menu when a primary navigation link is selected', async () => {
    signIn('Owner');
    const toggle = fixture.nativeElement.querySelector(
      'button.nav-more-button',
    ) as HTMLButtonElement;
    toggle.click();
    fixture.detectChanges();
    await fixture.whenStable();
    fixture.detectChanges();

    const link = fixture.nativeElement.querySelector('.nav-link') as HTMLAnchorElement;
    link.click();
    await fixture.whenStable();
    fixture.detectChanges();
    expect(fixture.componentInstance.menuOpen()).toBe(false);
  });
});
