import { ComponentFixture, TestBed } from '@angular/core/testing';
import { afterEach, describe, expect, it } from 'vitest';
import { ReportThemeSelectorComponent } from './report-theme-selector.component';

async function render(
  preference: 'system' | 'light' | 'dark',
): Promise<ComponentFixture<ReportThemeSelectorComponent>> {
  await TestBed.configureTestingModule({
    imports: [ReportThemeSelectorComponent],
  }).compileComponents();
  const fixture = TestBed.createComponent(ReportThemeSelectorComponent);
  fixture.componentRef.setInput('preference', preference);
  fixture.detectChanges();
  return fixture;
}

afterEach(() => TestBed.resetTestingModule());

describe('ReportThemeSelectorComponent', () => {
  it('renders Light, Dark and System options with accessible pressed state', async () => {
    const fixture = await render('dark');
    const element = fixture.nativeElement as HTMLElement;
    const buttons = Array.from(element.querySelectorAll<HTMLButtonElement>('button'));
    expect(buttons.map((button) => button.textContent?.trim())).toEqual([
      'System',
      'Light',
      'Dark',
    ]);
    expect(buttons.map((button) => button.getAttribute('data-testid'))).toEqual([
      'report-theme-system',
      'report-theme-light',
      'report-theme-dark',
    ]);
    expect(buttons.map((button) => button.type)).toEqual(['button', 'button', 'button']);
    expect(buttons.map((button) => button.getAttribute('aria-pressed'))).toEqual([
      'false',
      'false',
      'true',
    ]);
    expect(element.querySelector('fieldset')?.getAttribute('aria-labelledby')).toBe(
      'report-theme-label',
    );
  });

  it('emits valid selections and ignores unknown values', async () => {
    const fixture = await render('system');
    const element = fixture.nativeElement as HTMLElement;
    const selected: string[] = [];
    fixture.componentInstance.preferenceChange.subscribe((value) => selected.push(value));

    element.querySelector<HTMLButtonElement>('[data-testid="report-theme-light"]')!.click();
    element.querySelector<HTMLButtonElement>('[data-testid="report-theme-dark"]')!.click();
    fixture.componentInstance.select('sepia' as never);
    expect(selected).toEqual(['light', 'dark']);
  });
});
