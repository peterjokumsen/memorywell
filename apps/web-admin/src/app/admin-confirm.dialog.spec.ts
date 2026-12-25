import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MAT_DIALOG_DATA, MatDialogRef } from '@angular/material/dialog';
import { vi } from 'vitest';
import { AdminConfirmDialogComponent } from './admin-confirm.dialog';

describe('AdminConfirmDialogComponent', () => {
  let fixture: ComponentFixture<AdminConfirmDialogComponent>;
  let close: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    close = vi.fn();
    TestBed.configureTestingModule({
      imports: [AdminConfirmDialogComponent],
      providers: [
        {
          provide: MAT_DIALOG_DATA,
          useValue: {
            title: 'Revoke this invitation?',
            message: 'It cannot be claimed.',
            confirmLabel: 'Revoke invitation',
          },
        },
        { provide: MatDialogRef, useValue: { close } },
      ],
    });
    fixture = TestBed.createComponent(AdminConfirmDialogComponent);
    fixture.detectChanges();
  });

  function button(label: string): HTMLButtonElement {
    return Array.from(
      fixture.nativeElement.querySelectorAll('button') as NodeListOf<HTMLButtonElement>,
    ).find((item) => item.textContent?.trim() === label) as HTMLButtonElement;
  }

  it('renders content and closes with the selected result', () => {
    expect(fixture.nativeElement.textContent).toContain('Revoke this invitation?');
    expect(button('Revoke invitation').classList.contains('mw-confirm-danger')).toBe(true);
    button('Revoke invitation').click();
    expect(close).toHaveBeenCalledWith(true);
    button('Cancel').click();
    expect(close).toHaveBeenCalledWith(false);
  });
});
