import { ChangeDetectionStrategy, Component, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatCardModule } from '@angular/material/card';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { Router } from '@angular/router';
import { defaultBffClient, toUserFacingMessage } from '@memorywell/ts-lib-api-client';
import { isValidAlias } from '@memorywell/ts-lib-domain';
import { AuthService, SessionContextService } from '@memorywell/web-lib-auth';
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

    @switch (auth.state()) {
      @case ('loading') {
        <mat-card appearance="outlined" class="invite-card">
          <mat-card-content>Checking your session…</mat-card-content>
        </mat-card>
      }
      @case ('signed_out') {
        <mat-card appearance="outlined" class="invite-card">
          <mat-card-header>
            <mat-card-title role="heading" aria-level="2"
              >Sign in to claim your invitation</mat-card-title
            >
          </mat-card-header>
          <mat-card-content>
            <p>
              Use the verified identity your invitation was intended for, then continue claiming it.
            </p>
          </mat-card-content>
          <mat-card-actions>
            <a mat-flat-button color="primary" [href]="signInHref">Sign in with Microsoft</a>
          </mat-card-actions>
        </mat-card>
      }
      @case ('error') {
        <mat-card appearance="outlined" class="invite-card">
          <mat-card-header>
            <mat-card-title role="heading" aria-level="2">Session unavailable</mat-card-title>
          </mat-card-header>
          <mat-card-content>
            <p>
              {{ auth.errorMessage() }} Confirm your sign-in session before claiming an invitation.
            </p>
          </mat-card-content>
          <mat-card-actions>
            <button
              mat-flat-button
              color="primary"
              type="button"
              [disabled]="refreshing()"
              (click)="retrySession()"
            >
              {{ refreshing() ? 'Retrying…' : 'Retry session' }}
            </button>
          </mat-card-actions>
        </mat-card>
      }
      @default {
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
      }
    }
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
  readonly auth = inject(AuthService);
  private readonly session = inject(SessionContextService);
  private readonly router = inject(Router);
  code = '';
  displayAlias = '';
  readonly submitting = signal(false);
  readonly refreshing = signal(false);
  readonly statusMessage = signal<string | null>(null);
  readonly statusTone = signal<'info' | 'success' | 'error'>('info');

  get signInHref(): string {
    const path =
      typeof window === 'undefined'
        ? '/invite'
        : `${window.location.pathname}${window.location.search}`;
    return `/.auth/login/aad?post_login_redirect_uri=${encodeURIComponent(path || '/invite')}`;
  }

  async claim(): Promise<void> {
    if (!this.auth.isAuthenticated()) {
      this.statusTone.set('error');
      this.statusMessage.set('Sign in before claiming an invitation.');
      return;
    }
    if (!this.code.trim() || !isValidAlias(this.displayAlias)) {
      this.statusTone.set('error');
      this.statusMessage.set('Please enter a valid invite code and display alias.');
      return;
    }

    this.submitting.set(true);
    this.statusMessage.set(null);
    try {
      const claimed = await defaultBffClient.claimInvite(
        this.code.trim(),
        this.displayAlias.trim(),
      );
      await this.auth.loadSession();
      if (this.auth.state() !== 'ready') {
        this.statusTone.set('error');
        this.statusMessage.set(
          this.auth.state() === 'error'
            ? 'Your invitation was claimed, but we could not refresh your session. Please retry.'
            : 'Your invitation was claimed, but we could not confirm your household access yet. Please retry session.',
        );
        return;
      }
      const membership = this.auth
        .memberships()
        .find((candidate) => candidate.householdId === claimed.householdId);
      if (membership) {
        this.session.selectHousehold(membership.householdId);
      }
      this.statusTone.set('success');
      this.statusMessage.set('Invite claimed! Welcome to the Circle of Care.');
      await this.router.navigateByUrl('/dashboard');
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

  async retrySession(): Promise<void> {
    if (this.refreshing()) return;
    this.refreshing.set(true);
    try {
      await this.auth.loadSession();
    } finally {
      this.refreshing.set(false);
    }
  }
}
