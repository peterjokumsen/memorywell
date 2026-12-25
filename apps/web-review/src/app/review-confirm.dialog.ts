import { ChangeDetectionStrategy, Component, inject } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import {
  MAT_DIALOG_DATA,
  MatDialog,
  MatDialogModule,
  MatDialogRef,
} from '@angular/material/dialog';
import { firstValueFrom } from 'rxjs';

export interface ConfirmDialogData {
  title: string;
  message: string;
  confirmLabel: string;
  tone?: 'default' | 'danger';
}

/** Open the shared confirmation dialog and resolve to the user's choice. */
export async function openConfirm(dialog: MatDialog, data: ConfirmDialogData): Promise<boolean> {
  const dialogRef = dialog.open<ReviewConfirmDialog, ConfirmDialogData, boolean>(
    ReviewConfirmDialog,
    { data, autoFocus: 'first-tabbable' },
  );
  return (await firstValueFrom(dialogRef.afterClosed())) === true;
}

@Component({
  selector: 'mw-review-confirm-dialog',
  standalone: true,
  imports: [MatButtonModule, MatDialogModule],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <h2 mat-dialog-title>{{ data.title }}</h2>
    <mat-dialog-content>
      <p>{{ data.message }}</p>
    </mat-dialog-content>
    <mat-dialog-actions align="end">
      <button mat-button type="button" (click)="close(false)">Cancel</button>
      <button
        mat-flat-button
        [color]="data.tone === 'danger' ? 'warn' : 'primary'"
        [class.mw-confirm-danger]="data.tone === 'danger'"
        [class.mw-confirm-default]="data.tone !== 'danger'"
        type="button"
        (click)="close(true)"
      >
        {{ data.confirmLabel }}
      </button>
    </mat-dialog-actions>
  `,
})
export class ReviewConfirmDialog {
  readonly data = inject<ConfirmDialogData>(MAT_DIALOG_DATA);
  private readonly dialogRef = inject(MatDialogRef<ReviewConfirmDialog, boolean>);

  close(result: boolean): void {
    this.dialogRef.close(result);
  }
}
