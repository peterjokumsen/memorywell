import { ComponentFixture, TestBed } from '@angular/core/testing';
import { MAT_DIALOG_DATA, MatDialogRef } from '@angular/material/dialog';
import { vi } from 'vitest';
import { ReviewEditFlagDialog } from './review-edit-flag.dialog';

describe('ReviewEditFlagDialog', () => {
  let fixture: ComponentFixture<ReviewEditFlagDialog>;
  let component: ReviewEditFlagDialog;
  let close: ReturnType<typeof vi.fn>;

  function setup(reason = 'Original reason'): void {
    close = vi.fn();
    TestBed.configureTestingModule({
      imports: [ReviewEditFlagDialog],
      providers: [
        { provide: MAT_DIALOG_DATA, useValue: { reason, authorAlias: 'Gaga' } },
        { provide: MatDialogRef, useValue: { close } },
      ],
    });
    fixture = TestBed.createComponent(ReviewEditFlagDialog);
    component = fixture.componentInstance;
    fixture.detectChanges();
  }

  function textarea(): HTMLTextAreaElement {
    return fixture.nativeElement.querySelector('textarea') as HTMLTextAreaElement;
  }

  function saveButton(): HTMLButtonElement {
    return Array.from(
      fixture.nativeElement.querySelectorAll('button') as NodeListOf<HTMLButtonElement>,
    ).find((button) => button.textContent?.trim() === 'Save') as HTMLButtonElement;
  }

  it('renders the current reason and the flag author', () => {
    setup('Check this');
    expect(textarea().value).toBe('Check this');
    expect(fixture.nativeElement.textContent).toContain('Gaga');
  });

  it('tracks typed input in the reason signal', () => {
    setup();
    textarea().value = '  New reason  ';
    textarea().dispatchEvent(new Event('input'));
    expect(component.reason()).toBe('  New reason  ');
  });

  it('saves the trimmed reason', () => {
    setup();
    textarea().value = '  New reason  ';
    textarea().dispatchEvent(new Event('input'));
    saveButton().click();
    expect(close).toHaveBeenCalledWith('New reason');
  });

  it('disables Save and does nothing when the reason is blank', () => {
    setup('   ');
    expect(saveButton().disabled).toBe(true);
    component.save();
    expect(close).not.toHaveBeenCalled();
  });

  it('cancels with null', () => {
    setup();
    component.cancel();
    expect(close).toHaveBeenCalledWith(null);
  });
});
