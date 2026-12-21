import { ChangeDetectionStrategy, Component, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatCardModule } from '@angular/material/card';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { defaultBffClient, toUserFacingMessage } from '@memorywell/ts-lib-api-client';
import { isValidAlias } from '@memorywell/ts-lib-domain';
import { SessionContextService } from '@memorywell/web-lib-auth';
import { PageHeaderComponent, StatusBannerComponent } from '@memorywell/web-lib-ui';

@Component({
  selector: 'mw-invite-claim',
  standalone: true,
  imports: [
    FormsModule,
    MatButtonModule,
    MatCardModule,
    MatFormFieldModule,
    MatInputModule,
    PageHeaderComponent,
    StatusBannerComponent,
  ],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <mw-page-header
      title="Claim Your Family Invite"
      subtitle="Enter your invite code and choose how you'd like to be known in the chronicle."
    />

    <mw-status-banner [message]="statusMessage()" [tone]="statusTone()" />

    <mat-card appearance="outlined" class="invite-card">
      <mat-card-content>
        <form (ngSubmit)="claim()" class="invite-form">
          <mat-form-field appearance="outline">
            <mat-label>Invite Code</mat-label>
            <input matInput name="code" [(ngModel)]="code" required />
          </mat-form-field>

          <mat-form-field appearance="outline">
            <mat-label>Display Alias (e.g., Nana, Uncle Sam)</mat-label>
            <input matInput name="displayAlias" [(ngModel)]="displayAlias" required />
          </mat-form-field>

          <button mat-flat-button color="primary" type="submit" [disabled]="submitting()">
            {{ submitting() ? 'Claiming…' : 'Join Circle of Care' }}
          </button>
        </form>
      </mat-card-content>
    </mat-card>
  `,
  styles: [
    `
      .invite-card {
        width: 100%;
        max-width: 480px;
        min-width: 0;
        border-radius: var(--mw-radius-card);
      }
      .invite-form {
        display: flex;
        flex-direction: column;
        gap: 1rem;
      }
      .invite-form mat-form-field {
        width: 100%;
      }
    `,
  ],
})
export class InviteClaimComponent {
  private readonly session = inject(SessionContextService);
  code = '';
  displayAlias = '';
  readonly submitting = signal(false);
  readonly statusMessage = signal<string | null>(null);
  readonly statusTone = signal<'info' | 'success' | 'error'>('info');

  async claim(): Promise<void> {
    if (!this.code.trim() || !isValidAlias(this.displayAlias)) {
      this.statusTone.set('error');
      this.statusMessage.set('Please enter a valid invite code and display alias.');
      return;
    }

    this.submitting.set(true);
    try {
      await defaultBffClient.claimInvite(this.code.trim(), this.displayAlias.trim());
      this.statusTone.set('success');
      this.statusMessage.set('Invite claimed! Welcome to the Circle of Care.');
    } catch (err) {
      this.statusTone.set('error');
      this.statusMessage.set(
        toUserFacingMessage(
          err,
          'We could not claim this invite. Please check the code and try again.',
        ),
      );
    } finally {
      this.submitting.set(false);
    }
  }
}
