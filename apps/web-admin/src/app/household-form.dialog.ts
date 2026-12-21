import { ChangeDetectionStrategy, Component, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MAT_DIALOG_DATA, MatDialogModule, MatDialogRef } from '@angular/material/dialog';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import type { Household } from '@memorywell/ts-lib-domain';
import { ADMIN_DIALOG_STYLES } from './admin-dialog.shared';

export interface HouseholdFormPayload {
  name: string;
}

export interface HouseholdDialogData {
  household?: Household;
}

@Component({
  selector: 'mw-household-dialog',
  standalone: true,
  imports: [FormsModule, MatButtonModule, MatDialogModule, MatFormFieldModule, MatInputModule],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <h2 mat-dialog-title>{{ data.household ? 'Edit household' : 'New household' }}</h2>
    <form (ngSubmit)="save()" class="dialog-form">
      <mat-dialog-content class="dialog-fields">
        <mat-form-field appearance="outline" class="full-width">
          <mat-label>Household name</mat-label>
          <input matInput name="name" [(ngModel)]="name" autocomplete="off" required />
        </mat-form-field>
        @if (error()) {
          <p class="dialog-error" role="alert">{{ error() }}</p>
        }
      </mat-dialog-content>
      <mat-dialog-actions align="end">
        <button mat-button type="button" (click)="cancel()">Cancel</button>
        <button mat-flat-button color="primary" type="submit">
          {{ data.household ? 'Save changes' : 'Create household' }}
        </button>
      </mat-dialog-actions>
    </form>
  `,
  styles: [ADMIN_DIALOG_STYLES],
})
export class HouseholdFormDialogComponent {
  readonly data = inject<HouseholdDialogData>(MAT_DIALOG_DATA);
  private readonly dialogRef = inject(
    MatDialogRef<HouseholdFormDialogComponent, HouseholdFormPayload | null>,
  );
  readonly error = signal<string | null>(null);
  name = this.data.household?.name ?? '';

  save(): void {
    const name = this.name.trim();
    if (!name) {
      this.error.set('Enter a household name.');
      return;
    }
    this.dialogRef.close({ name });
  }

  cancel(): void {
    this.dialogRef.close(null);
  }
}
