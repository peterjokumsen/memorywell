import { ChangeDetectionStrategy, Component, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MAT_DIALOG_DATA, MatDialogModule, MatDialogRef } from '@angular/material/dialog';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { MatSelectModule } from '@angular/material/select';
import {
  CADENCE_OPTIONS,
  cadenceForChronicle,
  isValidAlias,
  normalizeCadenceMap,
  normalizeDisplayAlias,
  resolveDisplayAlias,
  withAlias,
  withCadence,
  type Cadence,
  type Contributor,
  type ContributorCadenceMap,
  type ContributorDisplayAlias,
  type Role,
} from '@memorywell/ts-lib-domain';
import { DIALOG_FORM_STYLES } from '@memorywell/web-lib-ui';
import { ROLE_OPTIONS } from './admin-dialog.shared';

export interface ContributorFormPayload {
  name: string;
  canonicalRelation: string;
  displayAlias: ContributorDisplayAlias;
  role: Role;
  cadence: Cadence;
  promptCadence: ContributorCadenceMap;
}

export interface ContributorDialogData {
  contributor?: Contributor;
  chronicleId?: string;
}

@Component({
  selector: 'mw-contributor-dialog',
  standalone: true,
  imports: [
    FormsModule,
    MatButtonModule,
    MatDialogModule,
    MatFormFieldModule,
    MatInputModule,
    MatSelectModule,
  ],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <h2 mat-dialog-title>{{ data.contributor ? 'Edit contributor' : 'Add contributor' }}</h2>
    <form (ngSubmit)="save()" class="dialog-form">
      <mat-dialog-content class="dialog-fields">
        <mat-form-field appearance="outline" class="full-width">
          <mat-label>Display alias</mat-label>
          <input
            matInput
            name="displayAlias"
            [(ngModel)]="displayAlias"
            autocomplete="off"
            required
          />
        </mat-form-field>
        <mat-form-field appearance="outline" class="full-width">
          <mat-label>Full name</mat-label>
          <input matInput name="name" [(ngModel)]="name" autocomplete="off" required />
        </mat-form-field>
        <mat-form-field appearance="outline" class="full-width">
          <mat-label>Relationship</mat-label>
          <input
            matInput
            name="canonicalRelation"
            [(ngModel)]="canonicalRelation"
            autocomplete="off"
            required
          />
        </mat-form-field>
        <mat-form-field appearance="outline" class="full-width">
          <mat-label>Role</mat-label>
          <mat-select name="role" [(ngModel)]="role" required>
            @for (option of roles; track option) {
              <mat-option [value]="option">{{ option }}</mat-option>
            }
          </mat-select>
        </mat-form-field>
        <mat-form-field appearance="outline" class="full-width">
          <mat-label>Prompt cadence</mat-label>
          <mat-select name="cadence" [(ngModel)]="cadence" required>
            @for (option of cadenceOptions; track option.value) {
              <mat-option [value]="option.value">{{ option.label }}</mat-option>
            }
          </mat-select>
        </mat-form-field>
        @if (error()) {
          <p class="dialog-error" role="alert">{{ error() }}</p>
        }
      </mat-dialog-content>
      <mat-dialog-actions align="end">
        <button mat-button type="button" (click)="cancel()">Cancel</button>
        <button mat-flat-button color="primary" type="submit">
          {{ data.contributor ? 'Save changes' : 'Add contributor' }}
        </button>
      </mat-dialog-actions>
    </form>
  `,
  styles: [DIALOG_FORM_STYLES],
})
export class ContributorFormDialogComponent {
  readonly data = inject<ContributorDialogData>(MAT_DIALOG_DATA);
  private readonly dialogRef = inject(
    MatDialogRef<ContributorFormDialogComponent, ContributorFormPayload | null>,
  );
  readonly roles = ROLE_OPTIONS;
  readonly cadenceOptions = CADENCE_OPTIONS;
  readonly error = signal<string | null>(null);
  name = this.data.contributor?.name ?? '';
  canonicalRelation = this.data.contributor?.canonicalRelation ?? '';
  displayAlias = resolveDisplayAlias(this.data.contributor?.displayAlias, this.data.chronicleId);
  role: Role = this.data.contributor?.role ?? 'Full Contributor';
  cadence: Cadence = cadenceForChronicle(this.data.contributor, this.data.chronicleId);

  save(): void {
    const name = this.name.trim();
    const canonicalRelation = this.canonicalRelation.trim();
    const displayAlias = this.displayAlias.trim();
    if (!name || !canonicalRelation || !isValidAlias(displayAlias)) {
      this.error.set('Enter a name, relationship, and valid display alias.');
      return;
    }
    const existingAliases = normalizeDisplayAlias(this.data.contributor?.displayAlias);
    const existingCadence = normalizeCadenceMap(this.data.contributor?.promptCadence);
    const targetChronicleId = this.data.chronicleId ?? Object.keys(existingAliases)[0] ?? undefined;
    const targetCadenceChronicle =
      targetChronicleId ?? Object.keys(existingCadence)[0] ?? undefined;
    this.dialogRef.close({
      name,
      canonicalRelation,
      displayAlias: withAlias(this.data.contributor?.displayAlias, targetChronicleId, displayAlias),
      role: this.role,
      cadence: this.cadence,
      promptCadence: withCadence(existingCadence, targetCadenceChronicle, this.cadence),
    });
  }

  cancel(): void {
    this.dialogRef.close(null);
  }
}
