import { ChangeDetectionStrategy, Component, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MAT_DIALOG_DATA, MatDialogModule, MatDialogRef } from '@angular/material/dialog';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { MatSelectModule } from '@angular/material/select';
import {
  CADENCE_OPTIONS,
  isValidAlias,
  type Cadence,
  type ChildChronicle,
  type Contributor,
  type Household,
  type Invite,
  type Role,
} from '@memorywell/ts-lib-domain';

const ROLE_OPTIONS: readonly Role[] = ['Owner', 'Full Contributor', 'Observer', 'Recipient'];

const ADMIN_DIALOG_STYLES = `
  .full-width {
    width: 100%;
    min-width: min(320px, 75vw);
  }
  .dialog-form {
    display: flex;
    flex-direction: column;
  }
  .dialog-fields {
    display: flex;
    flex-direction: column;
    gap: 0.25rem;
  }
  .dialog-error {
    margin: 0.25rem 0 0;
    color: #c94a4a;
    font-size: 0.875rem;
  }
`;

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

export interface ContributorFormPayload {
  name: string;
  canonicalRelation: string;
  displayAlias: string;
  role: Role;
  cadence: Cadence;
}

export interface ContributorDialogData {
  contributor?: Contributor;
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
  styles: [ADMIN_DIALOG_STYLES],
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
  displayAlias = this.data.contributor?.displayAlias ?? '';
  role: Role = this.data.contributor?.role ?? 'Full Contributor';
  cadence: Cadence = this.data.contributor?.cadence ?? 'monthly';

  save(): void {
    const name = this.name.trim();
    const canonicalRelation = this.canonicalRelation.trim();
    const displayAlias = this.displayAlias.trim();
    if (!name || !canonicalRelation || !isValidAlias(displayAlias)) {
      this.error.set('Enter a name, relationship, and valid display alias.');
      return;
    }
    this.dialogRef.close({
      name,
      canonicalRelation,
      displayAlias,
      role: this.role,
      cadence: this.cadence,
    });
  }

  cancel(): void {
    this.dialogRef.close(null);
  }
}

export interface InviteFormPayload {
  role: Invite['role'];
  canonicalRelation: string;
  expiresAt?: string;
}

@Component({
  selector: 'mw-invite-dialog',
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
    <h2 mat-dialog-title>New invitation</h2>
    <form (ngSubmit)="save()" class="dialog-form">
      <mat-dialog-content class="dialog-fields">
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
          <mat-label>Expiration date (optional)</mat-label>
          <input matInput type="date" name="expiresAt" [(ngModel)]="expiresAt" />
        </mat-form-field>
        @if (error()) {
          <p class="dialog-error" role="alert">{{ error() }}</p>
        }
      </mat-dialog-content>
      <mat-dialog-actions align="end">
        <button mat-button type="button" (click)="cancel()">Cancel</button>
        <button mat-flat-button color="primary" type="submit">Create invitation</button>
      </mat-dialog-actions>
    </form>
  `,
  styles: [ADMIN_DIALOG_STYLES],
})
export class InviteFormDialogComponent {
  private readonly dialogRef = inject(
    MatDialogRef<InviteFormDialogComponent, InviteFormPayload | null>,
  );
  readonly roles = ROLE_OPTIONS;
  readonly error = signal<string | null>(null);
  canonicalRelation = '';
  role: Role = 'Full Contributor';
  expiresAt = '';

  save(): void {
    const canonicalRelation = this.canonicalRelation.trim();
    if (!canonicalRelation) {
      this.error.set('Enter the relationship for this invitation.');
      return;
    }
    const payload: InviteFormPayload = { role: this.role, canonicalRelation };
    if (this.expiresAt.trim()) {
      payload.expiresAt = this.expiresAt.trim();
    }
    this.dialogRef.close(payload);
  }

  cancel(): void {
    this.dialogRef.close(null);
  }
}
