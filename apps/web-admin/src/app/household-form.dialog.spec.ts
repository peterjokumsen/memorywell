import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MAT_DIALOG_DATA, MatDialogRef } from '@angular/material/dialog';
import type { Household } from '@memorywell/ts-lib-domain';
import { vi } from 'vitest';
import { HouseholdDialogData, HouseholdFormDialogComponent } from './household-form.dialog';

describe('HouseholdFormDialogComponent', () => {
  let fixture: ComponentFixture<HouseholdFormDialogComponent>;
  let component: HouseholdFormDialogComponent;
  let close: ReturnType<typeof vi.fn>;

  function setup(data: HouseholdDialogData = {}): void {
    close = vi.fn();
    TestBed.configureTestingModule({
      imports: [HouseholdFormDialogComponent],
      providers: [
        { provide: MAT_DIALOG_DATA, useValue: data },
        { provide: MatDialogRef, useValue: { close } },
      ],
    });
    fixture = TestBed.createComponent(HouseholdFormDialogComponent);
    component = fixture.componentInstance;
    fixture.detectChanges();
  }

  it('renders the create title and empty name field by default', () => {
    setup();
    const text = fixture.nativeElement.textContent as string;
    expect(text).toContain('New household');
    expect(text).toContain('Create household');
    expect(component.name).toBe('');
  });

  it('prefills the name and edit labels when editing a household', () => {
    setup({ household: { id: 'h1', name: 'Jokumsen Family' } as Household });
    const text = fixture.nativeElement.textContent as string;
    expect(text).toContain('Edit household');
    expect(text).toContain('Save changes');
    expect(component.name).toBe('Jokumsen Family');
  });

  it('shows a validation error and does not close for a blank name', () => {
    setup();
    component.name = '   ';
    component.save();
    fixture.detectChanges();

    expect(component.error()).toBe('Enter a household name.');
    expect(fixture.nativeElement.querySelector('[role="alert"]').textContent).toContain(
      'Enter a household name.',
    );
    expect(close).not.toHaveBeenCalled();
  });

  it('closes with the trimmed name on save', () => {
    setup();
    component.name = '  New Family  ';
    component.save();

    expect(close).toHaveBeenCalledWith({ name: 'New Family' });
  });

  it('closes with null on cancel', () => {
    setup();
    component.cancel();

    expect(close).toHaveBeenCalledWith(null);
  });
});
