import { ComponentFixture, TestBed } from '@angular/core/testing';
import { afterEach, describe, expect, it } from 'vitest';
import {
  ReportFilterMenuComponent,
  type ReportFilterMenuOption,
} from './report-filter-menu.component';

async function render(inputs: {
  options: readonly ReportFilterMenuOption[];
  selected?: readonly string[];
  emptyMessage?: string;
  wide?: boolean;
}): Promise<ComponentFixture<ReportFilterMenuComponent>> {
  await TestBed.configureTestingModule({
    imports: [ReportFilterMenuComponent],
  }).compileComponents();
  const fixture = TestBed.createComponent(ReportFilterMenuComponent);
  fixture.componentRef.setInput('testId', 'filter-example');
  fixture.componentRef.setInput('label', 'Example');
  fixture.componentRef.setInput('legend', 'Example legend');
  fixture.componentRef.setInput('selectionLabel', 'All');
  fixture.componentRef.setInput('options', inputs.options);
  fixture.componentRef.setInput('selected', inputs.selected ?? []);
  fixture.componentRef.setInput('emptyMessage', inputs.emptyMessage ?? '');
  fixture.componentRef.setInput('wide', inputs.wide ?? false);
  fixture.detectChanges();
  return fixture;
}

afterEach(() => TestBed.resetTestingModule());

describe('ReportFilterMenuComponent', () => {
  it('renders options, counts, status icons, checked selections and emits toggles', async () => {
    const fixture = await render({
      options: [
        { value: 'changed', label: 'changed', icon: 'Δ', count: '3' },
        { value: 'new', label: 'new', icon: '+' },
      ],
      selected: ['changed'],
    });
    const element = fixture.nativeElement as HTMLElement;
    expect(element.querySelector('[data-testid="filter-example"]')).not.toBeNull();
    const checkboxes = Array.from(
      element.querySelectorAll<HTMLInputElement>('input[type="checkbox"]'),
    );
    expect(checkboxes.map((checkbox) => checkbox.value)).toEqual(['changed', 'new']);
    expect(checkboxes.map((checkbox) => checkbox.checked)).toEqual([true, false]);
    expect(element.querySelector('.status-icon')?.textContent?.trim()).toBe('Δ');
    expect(element.querySelector('.filter-option-count')?.textContent?.trim()).toBe('3');

    const toggles: string[] = [];
    fixture.componentInstance.optionToggle.subscribe((value) => toggles.push(value));
    checkboxes[1].dispatchEvent(new Event('change'));
    expect(toggles).toEqual(['new']);
  });

  it('marks wide menus and shows empty messages only when supplied', async () => {
    const fixture = await render({
      options: [],
      emptyMessage: 'No options available',
      wide: true,
    });
    const element = fixture.nativeElement as HTMLElement;
    expect(
      element.querySelector('.filter-options')?.classList.contains('filter-options--wide'),
    ).toBe(true);
    expect(element.querySelector('.filter-options-empty')?.textContent).toContain(
      'No options available',
    );
  });
});
