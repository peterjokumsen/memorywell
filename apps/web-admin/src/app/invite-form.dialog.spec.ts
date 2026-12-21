import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MatDialogRef } from '@angular/material/dialog';
import { vi } from 'vitest';
import { InviteFormDialogComponent } from './invite-form.dialog';

describe('InviteFormDialogComponent', () => {
  let fixture: ComponentFixture<InviteFormDialogComponent>;
  let component: InviteFormDialogComponent;
  let close: ReturnType<typeof vi.fn>;

  function setup(): void {
    close = vi.fn();
    TestBed.configureTestingModule({
      imports: [InviteFormDialogComponent],
      providers: [{ provide: MatDialogRef, useValue: { close } }],
    });
    fixture = TestBed.createComponent(InviteFormDialogComponent);
    component = fixture.componentInstance;
    fixture.detectChanges();
  }

  it('renders create defaults for a new invitation', () => {
    setup();
    const text = fixture.nativeElement.textContent as string;
    expect(text).toContain('New invitation');
    expect(text).toContain('Create invitation');
    expect(component.canonicalRelation).toBe('');
    expect(component.role).toBe('Full Contributor');
    expect(component.expiresAt).toBe('');
  });

  it('shows a validation error and does not close without a relationship', () => {
    setup();
    component.canonicalRelation = '   ';
    component.save();
    fixture.detectChanges();

    expect(component.error()).toBe('Enter the relationship for this invitation.');
    expect(fixture.nativeElement.querySelector('[role="alert"]').textContent).toContain(
      'Enter the relationship for this invitation.',
    );
    expect(close).not.toHaveBeenCalled();
  });

  it('closes with the trimmed relationship and omits a blank expiry', () => {
    setup();
    component.canonicalRelation = '  Aunt  ';
    component.expiresAt = '   ';
    component.save();

    expect(close).toHaveBeenCalledWith({ role: 'Full Contributor', canonicalRelation: 'Aunt' });
  });

  it('closes with the selected role and expiration date', () => {
    setup();
    component.canonicalRelation = '  Aunt  ';
    component.role = 'Observer';
    component.expiresAt = '2027-06-01';
    component.save();

    expect(close).toHaveBeenCalledWith({
      role: 'Observer',
      canonicalRelation: 'Aunt',
      expiresAt: '2027-06-01',
    });
  });

  it('closes with null on cancel', () => {
    setup();
    component.cancel();

    expect(close).toHaveBeenCalledWith(null);
  });
});
