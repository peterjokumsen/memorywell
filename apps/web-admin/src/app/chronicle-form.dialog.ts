import { ChangeDetectionStrategy, Component, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MAT_DIALOG_DATA, MatDialogModule, MatDialogRef } from '@angular/material/dialog';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import type { ChildChronicle } from '@memorywell/ts-lib-domain';
import { ADMIN_DIALOG_STYLES } from './admin-dialog.shared';

export interface ChronicleFormPayload {
  name: string;
  age: string;
}

export interface ChronicleDialogData {
  chronicle?: ChildChronicle;
  householdName?: string;
}

@Component({
  selector: 'mw-chronicle-dialog',
  standalone: true,
  imports: [FormsModule, MatButtonModule, MatDialogModule, MatFormFieldModule, MatInputModule],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <h2 mat-dialog-title>{{ data.chronicle ? 'Edit chronicle' : 'New chronicle' }}</h2>
    @if (data.householdName && !data.chronicle) {
      <p class="dialog-context">For {{ data.householdName }}</p>
    }
    <form (ngSubmit)="save()" class="dialog-form">
      <mat-dialog-content class="dialog-fields">
        <mat-form-field appearance="outline" class="full-width">
          <mat-label>Chronicle name</mat-label>
          <input matInput name="name" [(ngModel)]="name" autocomplete="off" required />
        </mat-form-field>
        <mat-form-field appearance="outline" class="full-width">
          <mat-label>Age or stage (optional)</mat-label>
          <input matInput name="age" [(ngModel)]="age" autocomplete="off" />
        </mat-form-field>
        @if (error()) {
          <p class="dialog-error" role="alert">{{ error() }}</p>
        }
      </mat-dialog-content>
      <mat-dialog-actions align="end">
        <button mat-button type="button" (click)="cancel()">Cancel</button>
        <button mat-flat-button color="primary" type="submit">
          {{ data.chronicle ? 'Save changes' : 'Create chronicle' }}
        </button>
      </mat-dialog-actions>
    </form>
  `,
  styles: [
    ADMIN_DIALOG_STYLES +
      `
        .dialog-context {
          margin: 0 1.5rem 0.5rem;
          color: var(--mw-text-muted);
        }
      `,
  ],
})
export class ChronicleFormDialogComponent {
  readonly data = inject<ChronicleDialogData>(MAT_DIALOG_DATA);
  private readonly dialogRef = inject(
    MatDialogRef<ChronicleFormDialogComponent, ChronicleFormPayload | null>,
  );
  readonly error = signal<string | null>(null);
  name = this.data.chronicle?.name ?? '';
  age = this.data.chronicle?.age ?? '';

  save(): void {
    const name = this.name.trim();
    if (!name) {
      this.error.set('Enter a chronicle name.');
      return;
    }
    this.dialogRef.close({ name, age: this.age.trim() });
  }

  cancel(): void {
    this.dialogRef.close(null);
  }
}
