import { ChangeDetectionStrategy, Component, inject, signal } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { MAT_DIALOG_DATA, MatDialogModule, MatDialogRef } from '@angular/material/dialog';

export interface EditFlagDialogData {
  reason: string;
  authorAlias: string;
}

@Component({
  selector: 'mw-review-edit-flag-dialog',
  standalone: true,
  imports: [MatButtonModule, MatDialogModule],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <h2 mat-dialog-title>Edit flag reason</h2>
    <mat-dialog-content>
      <label class="field-label" for="flag-reason">
        Reason shown for the flag from {{ data.authorAlias }}
      </label>
      <textarea id="flag-reason" rows="4" [value]="reason()" (input)="onInput($event)"></textarea>
    </mat-dialog-content>
    <mat-dialog-actions align="end">
      <button mat-button type="button" (click)="cancel()">Cancel</button>
      <button
        mat-flat-button
        color="primary"
        type="button"
        [disabled]="!reason().trim()"
        (click)="save()"
      >
        Save
      </button>
    </mat-dialog-actions>
  `,
  styles: [
    `
      .field-label {
        display: block;
        margin-bottom: 0.5rem;
        font-weight: 500;
      }
      textarea {
        width: 100%;
        box-sizing: border-box;
        padding: 0.5rem;
        border: 1px solid var(--mw-border, #8884);
        border-radius: 8px;
        font: inherit;
        resize: vertical;
        background: transparent;
        color: var(--mw-text);
      }
      textarea:focus-visible {
        outline: 2px solid currentColor;
        outline-offset: 2px;
      }
    `,
  ],
})
export class ReviewEditFlagDialog {
  readonly data = inject<EditFlagDialogData>(MAT_DIALOG_DATA);
  private readonly dialogRef = inject(MatDialogRef<ReviewEditFlagDialog, string | null>);
  readonly reason = signal(this.data.reason);

  onInput(event: Event): void {
    this.reason.set((event.target as HTMLTextAreaElement).value);
  }

  save(): void {
    const value = this.reason().trim();
    if (value) {
      this.dialogRef.close(value);
    }
  }

  cancel(): void {
    this.dialogRef.close(null);
  }
}
