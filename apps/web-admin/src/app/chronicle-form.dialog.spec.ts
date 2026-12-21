import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MAT_DIALOG_DATA, MatDialogRef } from '@angular/material/dialog';
import type { ChildChronicle } from '@memorywell/ts-lib-domain';
import { vi } from 'vitest';
import { ChronicleDialogData, ChronicleFormDialogComponent } from './chronicle-form.dialog';

describe('ChronicleFormDialogComponent', () => {
  let fixture: ComponentFixture<ChronicleFormDialogComponent>;
  let component: ChronicleFormDialogComponent;
  let close: ReturnType<typeof vi.fn>;

  function setup(data: ChronicleDialogData = {}): void {
    close = vi.fn();
    TestBed.configureTestingModule({
      imports: [ChronicleFormDialogComponent],
      providers: [
        { provide: MAT_DIALOG_DATA, useValue: data },
        { provide: MatDialogRef, useValue: { close } },
      ],
    });
    fixture = TestBed.createComponent(ChronicleFormDialogComponent);
    component = fixture.componentInstance;
    fixture.detectChanges();
  }

  it('renders the create title and household context by default', () => {
    setup({ householdName: 'Jokumsen Family' });
    const text = fixture.nativeElement.textContent as string;
    expect(text).toContain('New chronicle');
    expect(text).toContain('For Jokumsen Family');
    expect(text).toContain('Create chronicle');
    expect(component.name).toBe('');
    expect(component.age).toBe('');
  });

  it('prefills name and age and hides household context when editing', () => {
    setup({
      householdName: 'Jokumsen Family',
      chronicle: {
        id: 'c1',
        householdId: 'h1',
        name: 'Mila',
        age: '3 years',
        avatar: '',
        memoryCount: 1,
        lastActivity: '',
      } as ChildChronicle,
    });
    const text = fixture.nativeElement.textContent as string;
    expect(text).toContain('Edit chronicle');
    expect(text).toContain('Save changes');
    expect(text).not.toContain('For Jokumsen Family');
    expect(component.name).toBe('Mila');
    expect(component.age).toBe('3 years');
  });

  it('shows a validation error and does not close for a blank name', () => {
    setup();
    component.name = '   ';
    component.save();
    fixture.detectChanges();

    expect(component.error()).toBe('Enter a chronicle name.');
    expect(fixture.nativeElement.querySelector('[role="alert"]').textContent).toContain(
      'Enter a chronicle name.',
    );
    expect(close).not.toHaveBeenCalled();
  });

  it('closes with trimmed name and age on save', () => {
    setup();
    component.name = '  Theo  ';
    component.age = '  1 year  ';
    component.save();

    expect(close).toHaveBeenCalledWith({ name: 'Theo', age: '1 year' });
  });

  it('closes with null on cancel', () => {
    setup();
    component.cancel();

    expect(close).toHaveBeenCalledWith(null);
  });
});
