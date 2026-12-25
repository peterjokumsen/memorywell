import { ChangeDetectionStrategy, Component, inject } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import {
  MAT_DIALOG_DATA,
  MatDialog,
  MatDialogModule,
  MatDialogRef,
} from '@angular/material/dialog';
import { firstValueFrom } from 'rxjs';

export interface AdminConfirmData {
  title: string;
  message: string;
  confirmLabel: string;
}

export async function openAdminConfirm(
  dialog: MatDialog,
  data: AdminConfirmData,
): Promise<boolean> {
  const ref = dialog.open<AdminConfirmDialogComponent, AdminConfirmData, boolean>(
    AdminConfirmDialogComponent,
    { data, autoFocus: 'first-tabbable' },
  );
  return (await firstValueFrom(ref.afterClosed())) === true;
}

@Component({
  selector: 'mw-admin-confirm-dialog',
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
        color="warn"
        class="mw-confirm-danger"
        type="button"
        (click)="close(true)"
      >
        {{ data.confirmLabel }}
      </button>
    </mat-dialog-actions>
  `,
})
export class AdminConfirmDialogComponent {
  readonly data = inject<AdminConfirmData>(MAT_DIALOG_DATA);
  private readonly dialogRef = inject(MatDialogRef<AdminConfirmDialogComponent, boolean>);

  close(result: boolean): void {
    this.dialogRef.close(result);
  }
}
