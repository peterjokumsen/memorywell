import { ChangeDetectionStrategy, Component, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MAT_DIALOG_DATA, MatDialogModule, MatDialogRef } from '@angular/material/dialog';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';

export interface CreateEntityDialogData {
  title: string;
  fieldLabel: string;
  submitLabel: string;
}

@Component({
  selector: 'mw-create-entity-dialog',
  standalone: true,
  imports: [FormsModule, MatButtonModule, MatDialogModule, MatFormFieldModule, MatInputModule],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <h2 mat-dialog-title>{{ data.title }}</h2>
    <form (ngSubmit)="save()" class="dialog-form">
      <mat-dialog-content class="dialog-fields">
        <mat-form-field appearance="outline" class="full-width">
          <mat-label>{{ data.fieldLabel }}</mat-label>
          <input matInput name="name" [(ngModel)]="name" autocomplete="off" required />
        </mat-form-field>
        @if (error()) {
          <p class="dialog-error" role="alert">{{ error() }}</p>
        }
      </mat-dialog-content>
      <mat-dialog-actions align="end">
        <button mat-button type="button" (click)="cancel()">Cancel</button>
        <button mat-flat-button color="primary" type="submit">{{ data.submitLabel }}</button>
      </mat-dialog-actions>
    </form>
  `,
  styles: [
    `
      .dialog-form {
        display: flex;
        flex-direction: column;
      }
      .dialog-fields {
        display: flex;
        flex-direction: column;
        gap: 0.25rem;
      }
      .full-width {
        width: 100%;
        min-width: min(320px, 75vw);
      }
      .dialog-error {
        margin: 0.25rem 0 0;
        color: #c94a4a;
        font-size: 0.875rem;
      }
    `,
  ],
})
export class CreateEntityDialogComponent {
  readonly data = inject<CreateEntityDialogData>(MAT_DIALOG_DATA);
  private readonly dialogRef = inject(MatDialogRef<CreateEntityDialogComponent, string | null>);
  readonly error = signal<string | null>(null);
  name = '';

  save(): void {
    const value = this.name.trim();
    if (!value) {
      this.error.set(`Enter a ${this.data.fieldLabel.toLowerCase()}.`);
      return;
    }
    this.dialogRef.close(value);
  }

  cancel(): void {
    this.dialogRef.close(null);
  }
}
