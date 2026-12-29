import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MAT_DIALOG_DATA, MatDialogRef } from '@angular/material/dialog';
import { vi } from 'vitest';
import { ContributorDialogData, ContributorFormDialogComponent } from './contributor-form.dialog';

describe('ContributorFormDialogComponent', () => {
  let fixture: ComponentFixture<ContributorFormDialogComponent>;
  let component: ContributorFormDialogComponent;
  let close: ReturnType<typeof vi.fn>;

  function setup(data: ContributorDialogData = {}): void {
    close = vi.fn();
    TestBed.configureTestingModule({
      imports: [ContributorFormDialogComponent],
      providers: [
        { provide: MAT_DIALOG_DATA, useValue: data },
        { provide: MatDialogRef, useValue: { close } },
      ],
    });
    fixture = TestBed.createComponent(ContributorFormDialogComponent);
    component = fixture.componentInstance;
    fixture.detectChanges();
  }

  it('shows a validation error when required fields are missing', () => {
    setup();
    component.name = 'June Hansen';
    component.save();
    fixture.detectChanges();

    expect(component.error()).toBe('Enter a name, relationship, and valid display alias.');
    expect(fixture.nativeElement.querySelector('[role="alert"]').textContent).toContain(
      'Enter a name, relationship, and valid display alias.',
    );
    expect(close).not.toHaveBeenCalled();
  });

  it('shows a validation error when the display alias is too long', () => {
    setup();
    component.name = 'June Hansen';
    component.canonicalRelation = 'Grandmother';
    component.displayAlias = 'a'.repeat(61);
    component.save();

    expect(component.error()).toBe('Enter a name, relationship, and valid display alias.');
    expect(close).not.toHaveBeenCalled();
  });

  it('closes with null on cancel', () => {
    setup();
    component.cancel();

    expect(close).toHaveBeenCalledWith(null);
  });
});
