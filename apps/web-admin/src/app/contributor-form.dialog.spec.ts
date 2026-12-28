import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MAT_DIALOG_DATA, MatDialogRef } from '@angular/material/dialog';
import type { Contributor } from '@memorywell/ts-lib-domain';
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

  it('renders create defaults for a new contributor', () => {
    setup();
    const text = fixture.nativeElement.textContent as string;
    expect(text).toContain('Add contributor');
    expect(text).toContain('Role');
    expect(text).toContain('Prompt cadence');
    expect(component.name).toBe('');
    expect(component.canonicalRelation).toBe('');
    expect(component.displayAlias).toBe('');
    expect(component.role).toBe('Full Contributor');
    expect(component.cadence).toBe('monthly');
  });

  it('prefills all fields when editing a contributor', () => {
    setup({
      contributor: {
        id: 'p1',
        householdId: 'h1',
        name: 'June Hansen',
        canonicalRelation: 'Grandmother',
        displayAlias: { c1: 'Grandma June', c2: 'Granny' },
        role: 'Owner',
        cadence: 'weekly',
      } as Contributor,
      chronicleId: 'c2',
    });
    const text = fixture.nativeElement.textContent as string;
    expect(text).toContain('Edit contributor');
    expect(text).toContain('Save changes');
    expect(component.name).toBe('June Hansen');
    expect(component.canonicalRelation).toBe('Grandmother');
    expect(component.displayAlias).toBe('Granny');
    expect(component.role).toBe('Owner');
    expect(component.cadence).toBe('weekly');
  });

  it('prefills and preserves per-chronicle prompt cadence when editing', () => {
    setup({
      contributor: {
        id: 'p1',
        householdId: 'h1',
        name: 'June Hansen',
        canonicalRelation: 'Grandmother',
        displayAlias: { c1: 'Grandma June', c2: 'Granny' },
        role: 'Owner',
        cadence: 'monthly',
        promptCadence: { c1: 'weekly', c2: 'none' },
      } as Contributor,
      chronicleId: 'c2',
    });
    expect(component.cadence).toBe('none');
    component.cadence = 'special-occasions';
    component.save();
    expect(close).toHaveBeenCalledWith(
      expect.objectContaining({
        promptCadence: { c1: 'weekly', c2: 'special-occasions' },
      }),
    );
  });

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

  it('closes with trimmed values and the selected role and cadence', () => {
    setup({ chronicleId: 'c1' });
    component.name = '  Bea Hansen  ';
    component.canonicalRelation = '  Cousin  ';
    component.displayAlias = '  Cousin Bea  ';
    component.role = 'Observer';
    component.cadence = 'weekly';
    component.save();

    expect(close).toHaveBeenCalledWith({
      name: 'Bea Hansen',
      canonicalRelation: 'Cousin',
      displayAlias: { c1: 'Cousin Bea' },
      role: 'Observer',
      cadence: 'weekly',
      promptCadence: { c1: 'weekly' },
    });
  });

  it('preserves aliases for other chronicles when editing', () => {
    setup({
      contributor: {
        id: 'p1',
        householdId: 'h1',
        name: 'June Hansen',
        canonicalRelation: 'Grandmother',
        displayAlias: { c1: 'Grandma June', c2: 'Granny' },
        role: 'Owner',
        cadence: 'weekly',
      } as Contributor,
      chronicleId: 'c2',
    });
    component.displayAlias = 'Nana';
    component.save();

    expect(close).toHaveBeenCalledWith(
      expect.objectContaining({
        displayAlias: { c1: 'Grandma June', c2: 'Nana' },
      }),
    );
  });

  it('closes with null on cancel', () => {
    setup();
    component.cancel();

    expect(close).toHaveBeenCalledWith(null);
  });
});
