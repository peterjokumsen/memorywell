import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MAT_DIALOG_DATA, MatDialogRef } from '@angular/material/dialog';
import { vi } from 'vitest';
import { CreateEntityDialogComponent, CreateEntityDialogData } from './dashboard-create.dialog';

describe('CreateEntityDialogComponent', () => {
  let fixture: ComponentFixture<CreateEntityDialogComponent>;
  let component: CreateEntityDialogComponent;
  let close: ReturnType<typeof vi.fn>;

  const data: CreateEntityDialogData = {
    title: 'New household',
    fieldLabel: 'Household name',
    submitLabel: 'Create household',
  };

  function setup(): void {
    close = vi.fn();
    TestBed.configureTestingModule({
      imports: [CreateEntityDialogComponent],
      providers: [
        { provide: MAT_DIALOG_DATA, useValue: data },
        { provide: MatDialogRef, useValue: { close } },
      ],
    });
    fixture = TestBed.createComponent(CreateEntityDialogComponent);
    component = fixture.componentInstance;
    fixture.detectChanges();
  }

  it('renders the configured title, field label, and submit label', () => {
    setup();
    const text = fixture.nativeElement.textContent as string;
    expect(text).toContain('New household');
    expect(text).toContain('Household name');
    expect(text).toContain('Create household');
  });

  it('shows a validation error and does not close for a blank value', () => {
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

  it('closes with the trimmed value on save', () => {
    setup();
    component.name = '  Family  ';
    component.save();

    expect(close).toHaveBeenCalledWith('Family');
  });

  it('closes with null on cancel', () => {
    setup();
    component.cancel();

    expect(close).toHaveBeenCalledWith(null);
  });
});
