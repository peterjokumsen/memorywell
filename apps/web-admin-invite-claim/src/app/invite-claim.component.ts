import { ChangeDetectionStrategy, Component, effect, inject, signal } from '@angular/core';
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

    @if (pendingClaim()) {
      <mat-card appearance="outlined" class="invite-card">
        <mat-card-header>
          <mat-card-title role="heading" aria-level="2">Confirm household access</mat-card-title>
        </mat-card-header>
        <mat-card-content>
          <p>
            Your invitation was claimed. Confirm your household access without submitting the invite
            again.
          </p>
        </mat-card-content>
        <mat-card-actions>
          @if (auth.signedOut()) {
            <a mat-flat-button color="primary" [href]="signInHref">Sign in with Microsoft</a>
          } @else {
            <button
              mat-flat-button
              color="primary"
              type="button"
              [disabled]="refreshing() || submitting()"
              (click)="retrySession()"
            >
              {{ refreshing() || submitting() ? 'Checking session…' : 'Retry session' }}
            </button>
          }
        </mat-card-actions>
      </mat-card>
    } @else {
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
                Use the verified identity your invitation was intended for, then continue claiming
                it.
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
                {{ auth.errorMessage() }} Confirm your sign-in session before claiming an
                invitation.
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
  readonly pendingClaim = signal<{
    householdId: string;
    contributorId?: string;
    role?: string;
    claimantUserId: string;
    claimantIdentityProvider: string;
  } | null>(null);
  readonly statusMessage = signal<string | null>(null);
  readonly statusTone = signal<'info' | 'success' | 'error'>('info');

  constructor() {
    effect(() => {
      const pending = this.pendingClaim();
      const principal = this.auth.principal();
      const state = this.auth.state();
      if (
        !pending ||
        !principal ||
        !this.isVerifiedSessionState(state) ||
        this.matchesClaimant(pending, principal)
      ) {
        return;
      }
      this.clearPendingForAccountChange();
    });
  }

  get signInHref(): string {
    const path =
      typeof window === 'undefined'
        ? '/invite'
        : `${window.location.pathname}${window.location.search}`;
    return `/.auth/login/aad?post_login_redirect_uri=${encodeURIComponent(path || '/invite')}`;
  }

  async claim(): Promise<void> {
    if (this.pendingClaim()) {
      await this.retrySession();
      return;
    }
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
      if (!claimed.householdId?.trim()) {
        this.statusTone.set('error');
        this.statusMessage.set(
          'Your invitation was claimed, but no household was returned. Do not resubmit the invite; contact support.',
        );
        return;
      }
      const claimant = this.auth.principal();
      if (!claimant) {
        this.statusTone.set('error');
        this.statusMessage.set(
          'Your invitation was claimed, but we could not verify your account. Sign in again and retry the session check.',
        );
        return;
      }
      this.code = '';
      this.pendingClaim.set({
        householdId: claimed.householdId,
        contributorId: claimed.contributorId?.trim() || undefined,
        role: claimed.role,
        claimantUserId: claimant.userId,
        claimantIdentityProvider: claimant.identityProvider,
      });
      await this.confirmClaimedMembership();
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
    if (this.refreshing() || this.submitting()) return;
    this.refreshing.set(true);
    try {
      if (this.pendingClaim()) {
        await this.confirmClaimedMembership();
      } else {
        await this.auth.loadSession();
      }
    } finally {
      this.refreshing.set(false);
    }
  }

  private async confirmClaimedMembership(): Promise<void> {
    const pending = this.pendingClaim();
    if (!pending) return;
    await this.auth.loadSession();
    const principal = this.auth.principal();
    const state = this.auth.state();
    if (
      principal &&
      this.isVerifiedSessionState(state) &&
      !this.matchesClaimant(pending, principal)
    ) {
      this.clearPendingForAccountChange();
      return;
    }
    if (state === 'ready') {
      const membership = this.auth
        .memberships()
        .find(
          (candidate) =>
            candidate.householdId === pending.householdId &&
            (!pending.contributorId || candidate.contributorId === pending.contributorId) &&
            (!pending.role || candidate.role === pending.role),
        );
      if (membership) {
        this.pendingClaim.set(null);
        this.session.selectHousehold(membership.householdId);
        this.statusTone.set('success');
        this.statusMessage.set('Invite claimed! Welcome to the Circle of Care.');
        await this.router.navigateByUrl('/dashboard');
        return;
      }
    }
    this.statusTone.set('error');
    this.statusMessage.set(
      state === 'error'
        ? 'Your invitation was claimed, but we could not refresh your session. Retry the session check without resubmitting the invite.'
        : 'Your invitation was claimed, but we could not confirm access to the claimed household yet. Retry the session check without resubmitting the invite.',
    );
  }

  private isVerifiedSessionState(state: ReturnType<AuthService['state']>): boolean {
    return state === 'ready' || state === 'setup_required' || state === 'unassigned';
  }

  private matchesClaimant(
    pending: {
      claimantUserId: string;
      claimantIdentityProvider: string;
    },
    principal: NonNullable<ReturnType<AuthService['principal']>>,
  ): boolean {
    return (
      pending.claimantUserId === principal.userId &&
      pending.claimantIdentityProvider.toLowerCase() === principal.identityProvider.toLowerCase()
    );
  }

  private clearPendingForAccountChange(): void {
    this.pendingClaim.set(null);
    this.statusTone.set('error');
    this.statusMessage.set(
      'The signed-in account changed before this invitation could be confirmed. Sign in as the claimant and enter a new invitation to continue.',
    );
  }
}
