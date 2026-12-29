import { ComponentFixture, TestBed } from '@angular/core/testing';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import { PAGE_RELOAD, ShellReloadFallbackComponent } from './shell-reload-fallback.component';

describe('ShellReloadFallbackComponent', () => {
  let fixture: ComponentFixture<ShellReloadFallbackComponent>;
  let reloadPage: ReturnType<typeof vi.fn>;

  beforeEach(async () => {
    reloadPage = vi.fn();
    await TestBed.configureTestingModule({
      imports: [ShellReloadFallbackComponent],
      providers: [{ provide: PAGE_RELOAD, useValue: reloadPage }],
    }).compileComponents();
    fixture = TestBed.createComponent(ShellReloadFallbackComponent);
    fixture.componentRef.setInput('title', 'Session controls unavailable');
    fixture.componentRef.setInput('message', 'Reload to try again.');
    fixture.detectChanges();
  });

  it('renders an accessible recovery message and reload action', () => {
    const element = fixture.nativeElement as HTMLElement;
    const alert = element.querySelector('[role="alert"]');
    expect(alert?.textContent).toContain('Session controls unavailable');
    expect(alert?.textContent).toContain('Reload to try again.');
    expect(alert?.classList.contains('shell-reload-fallback--compact')).toBe(false);
    expect(element.querySelector('button')?.textContent).toContain('Reload page');
  });

  it('supports compact header fallback rendering', () => {
    fixture.componentRef.setInput('compact', true);
    fixture.detectChanges();
    expect(fixture.nativeElement.querySelector('.shell-reload-fallback--compact')).not.toBeNull();
  });

  it('reloads the page from the recovery action', () => {
    (fixture.nativeElement.querySelector('button') as HTMLButtonElement).click();
    expect(reloadPage).toHaveBeenCalledTimes(1);
  });
});
