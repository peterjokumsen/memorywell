import { ChangeDetectionStrategy, Component, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatCardModule } from '@angular/material/card';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { MatSelectModule } from '@angular/material/select';
import { defaultBffClient, toUserFacingMessage } from '@memorywell/ts-lib-api-client';
import { CADENCE_OPTIONS, type Cadence, isValidAlias } from '@memorywell/ts-lib-domain';
import { AuthService, SessionContextService } from '@memorywell/web-lib-auth';
import { PageHeaderComponent, StatusBannerComponent } from '@memorywell/web-lib-ui';

@Component({
  selector: 'mw-capture',
  standalone: true,
  imports: [
    FormsModule,
    MatButtonModule,
    MatCardModule,
    MatFormFieldModule,
    MatInputModule,
    MatSelectModule,
    PageHeaderComponent,
    StatusBannerComponent,
  ],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <mw-page-header
      title="Capture a Memory"
      subtitle="Share a moment, choose your display alias, and set your prompt cadence."
    />

    <mw-status-banner [message]="statusMessage()" [tone]="statusTone()" />

    <div class="capture-grid">
      <mat-card appearance="outlined" class="capture-card">
        <mat-card-header>
          <mat-card-title>New Memory</mat-card-title>
        </mat-card-header>
        <mat-card-content>
          <form (ngSubmit)="saveMemory()" class="capture-form">
            <mat-form-field appearance="outline">
              <mat-label>Display Alias</mat-label>
              <input matInput name="alias" [(ngModel)]="alias" required />
            </mat-form-field>

            <mat-form-field appearance="outline">
              <mat-label>Memory</mat-label>
              <textarea matInput rows="5" name="text" [(ngModel)]="text" required></textarea>
            </mat-form-field>

            <button mat-flat-button color="primary" type="submit" [disabled]="saving()">
              {{ saving() ? 'Saving…' : 'Save Memory' }}
            </button>
          </form>
        </mat-card-content>
      </mat-card>

      <mat-card appearance="outlined" class="capture-card">
        <mat-card-header>
          <mat-card-title>Prompt Cadence</mat-card-title>
        </mat-card-header>
        <mat-card-content>
          <mat-form-field appearance="outline" class="full-width">
            <mat-label>How often should Prompter check in?</mat-label>
            <mat-select [(ngModel)]="cadence">
              @for (opt of cadenceOptions; track opt.value) {
                <mat-option [value]="opt.value">{{ opt.label }} — {{ opt.description }}</mat-option>
              }
            </mat-select>
          </mat-form-field>
        </mat-card-content>
      </mat-card>
    </div>
  `,
  styles: [
    `
      .capture-grid {
        display: grid;
        grid-template-columns: repeat(auto-fit, minmax(min(18.75rem, 100%), 1fr));
        gap: 1.5rem;
      }
      .capture-card {
        min-width: 0;
        border-radius: var(--mw-radius-card);
      }
      .capture-form {
        display: flex;
        flex-direction: column;
        gap: 1rem;
        margin-top: 0.75rem;
      }
      .capture-form mat-form-field {
        width: 100%;
      }
      .full-width {
        width: 100%;
        margin-top: 0.75rem;
      }
    `,
  ],
})
export class CaptureComponent {
  private readonly auth = inject(AuthService);
  private readonly session = inject(SessionContextService);

  readonly cadenceOptions = CADENCE_OPTIONS;
  alias = 'Family Member';
  text = '';
  cadence: Cadence = 'monthly';

  readonly saving = signal(false);
  readonly statusMessage = signal<string | null>(null);
  readonly statusTone = signal<'info' | 'success' | 'error'>('info');

  async saveMemory(): Promise<void> {
    if (!isValidAlias(this.alias) || !this.text.trim()) {
      this.statusTone.set('error');
      this.statusMessage.set('Please enter a valid alias and memory text.');
      return;
    }

    const chronicleId = this.session.activeChronicleId() ?? 'default';
    const contributorId = this.auth.principal()?.userId;
    if (!contributorId) {
      this.statusTone.set('error');
      this.statusMessage.set('Please sign in before saving a memory.');
      return;
    }

    this.saving.set(true);
    try {
      await defaultBffClient.createMemory({
        chronicleId,
        contributorId,
        alias: this.alias.trim(),
        text: this.text.trim(),
      });
      this.text = '';
      this.statusTone.set('success');
      this.statusMessage.set('Memory saved to chronicle.');
    } catch (err) {
      this.statusTone.set('error');
      this.statusMessage.set(
        toUserFacingMessage(err, 'We could not save your memory. Please try again.'),
      );
    } finally {
      this.saving.set(false);
    }
  }
}
