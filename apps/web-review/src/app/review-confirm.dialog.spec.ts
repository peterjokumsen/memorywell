import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MAT_DIALOG_DATA, MatDialogRef } from '@angular/material/dialog';
import { vi } from 'vitest';
import { ReviewConfirmDialog } from './review-confirm.dialog';

describe('ReviewConfirmDialog', () => {
  let fixture: ComponentFixture<ReviewConfirmDialog>;
  let component: ReviewConfirmDialog;
  let close: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    close = vi.fn();
    TestBed.configureTestingModule({
      imports: [ReviewConfirmDialog],
      providers: [
        {
          provide: MAT_DIALOG_DATA,
          useValue: {
            title: 'Hide this flag?',
            message: 'It will be hidden.',
            confirmLabel: 'Hide',
          },
        },
        { provide: MatDialogRef, useValue: { close } },
      ],
    });
    fixture = TestBed.createComponent(ReviewConfirmDialog);
    component = fixture.componentInstance;
    fixture.detectChanges();
  });

  function button(label: string): HTMLButtonElement {
    return Array.from(
      fixture.nativeElement.querySelectorAll('button') as NodeListOf<HTMLButtonElement>,
    ).find((item) => item.textContent?.trim() === label) as HTMLButtonElement;
  }

  it('renders the title, message and confirm label', () => {
    const text = fixture.nativeElement.textContent as string;
    expect(text).toContain('Hide this flag?');
    expect(text).toContain('It will be hidden.');
    expect(text).toContain('Hide');
  });

  it('confirms with true', () => {
    button('Hide').click();
    expect(close).toHaveBeenCalledWith(true);
  });

  it('cancels with false', () => {
    button('Cancel').click();
    expect(close).toHaveBeenCalledWith(false);
    component.close(false);
    expect(close).toHaveBeenCalledTimes(2);
  });

  it('styles destructive confirmations distinctly from default confirmations', () => {
    const confirm = button('Hide');
    expect(confirm.classList.contains('mw-confirm-default')).toBe(true);
    expect(confirm.classList.contains('mw-confirm-danger')).toBe(false);

    TestBed.resetTestingModule();
    TestBed.configureTestingModule({
      imports: [ReviewConfirmDialog],
      providers: [
        {
          provide: MAT_DIALOG_DATA,
          useValue: {
            title: 'Hide this memory?',
            message: 'It will be hidden.',
            confirmLabel: 'Hide memory',
            tone: 'danger',
          },
        },
        { provide: MatDialogRef, useValue: { close } },
      ],
    });
    fixture = TestBed.createComponent(ReviewConfirmDialog);
    fixture.detectChanges();
    const danger = button('Hide memory');
    expect(danger.classList.contains('mw-confirm-danger')).toBe(true);
    expect(danger.classList.contains('mw-confirm-default')).toBe(false);
  });
});
