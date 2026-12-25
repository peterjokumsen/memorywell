import { TestBed } from '@angular/core/testing';
import { describe, expect, it } from 'vitest';
import { AppShellComponent } from './app-shell.component';

describe('AppShellComponent', () => {
  it('renders reusable navigation, current state and availability', async () => {
    await TestBed.configureTestingModule({ imports: [AppShellComponent] }).compileComponents();
    const fixture = TestBed.createComponent(AppShellComponent);
    fixture.componentRef.setInput('activeSection', 'overview');
    fixture.componentRef.setInput('dashboardAvailable', true);
    fixture.componentRef.setInput('screenshotsAvailable', false);
    fixture.componentRef.setInput('themePreference', 'system');
    const selected: string[] = [];
    fixture.componentInstance.sectionChange.subscribe((value) => selected.push(value));
    fixture.detectChanges();

    const element = fixture.nativeElement as HTMLElement;
    expect(element.querySelector('.shell-title')?.textContent).toContain('CI Dashboard');
    expect(
      element.querySelector('[data-testid="nav-overview"]')?.getAttribute('aria-current'),
    ).toBe('page');
    expect(element.querySelector('[data-testid="nav-screenshots"]')?.textContent).toContain(
      'unavailable',
    );
    expect(element.querySelectorAll('[data-testid^="report-theme-"]')).toHaveLength(3);

    element.querySelector<HTMLButtonElement>('[data-testid="nav-nx"]')!.click();
    expect(selected).toEqual(['nx']);
  });

  it('can omit the shell theme control when the section owns a theme control', async () => {
    await TestBed.configureTestingModule({ imports: [AppShellComponent] }).compileComponents();
    const fixture = TestBed.createComponent(AppShellComponent);
    fixture.componentRef.setInput('activeSection', 'screenshots');
    fixture.componentRef.setInput('themePreference', 'dark');
    fixture.componentRef.setInput('showThemeControl', false);
    fixture.detectChanges();
    expect(
      (fixture.nativeElement as HTMLElement).querySelector('mw-report-theme-selector'),
    ).toBeNull();
  });
});
