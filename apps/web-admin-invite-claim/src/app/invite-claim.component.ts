import { ChangeDetectionStrategy, Component, effect, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatCardModule } from '@angular/material/card';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { Router } from '@angular/router';
import { ApiError, defaultBffClient, toUserFacingMessage } from '@memorywell/ts-lib-api-client';
import { isValidAlias } from '@memorywell/ts-lib-domain';
import { AuthService, SessionContextService } from '@memorywell/web-lib-auth';
import {
  JourneyStepsComponent,
  PageHeaderComponent,
  StatusBannerComponent,
  type JourneyStep,
} from '@memorywell/web-lib-ui';

function errorStatus(err: unknown): number {
  if (err instanceof ApiError) return err.status;
  if (typeof err === 'object' && err !== null && 'status' in err) {
    const status = (err as { status?: unknown }).status;
    if (typeof status === 'number') return status;
  }
  return 0;
}

function claimErrorMessage(err: unknown): string {
  switch (errorStatus(err)) {
    case 400:
      return 'Some invitation details are missing or look invalid. Check the code and display alias, then try again.';
    case 401:
      return 'Your session expired before the invitation could be claimed. Sign in again with the invited account, then retry.';
    case 403:
      return 'This account does not have permission to claim this invitation. Sign in with the invited account.';
    case 404:
      return 'We could not find an invitation with that code. Check it for typos, or ask the household owner for a new code.';
    case 409:
      return 'This invitation was already claimed or conflicts with an existing alias. Ask the household owner for a new invitation if you still need access.';
    case 410:
      return 'This invitation has expired or was revoked. Ask the household owner for a new invitation.';
    case 429:
      return 'Too many claim attempts. Wait a minute, then try again.';
    default:
      return toUserFacingMessage(
        err,
        'We could not claim this invite. Please check the code and try again.',
      );
  }
}

@Component({
  selector: 'mw-invite-claim',
  standalone: true,
  imports: [
    FormsModule,
    MatButtonModule,
    MatCardModule,
    MatFormFieldModule,
    MatInputModule,
    JourneyStepsComponent,
    PageHeaderComponent,
    StatusBannerComponent,
  ],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <mw-page-header
      title="Claim Your Family Invite"
      subtitle="Join your family's Circle of Care and start sharing the stories you want remembered."
    />

    <mw-status-banner [message]="statusMessage()" [tone]="statusTone()" />

    @if (pendingClaim()) {
      <mat-card appearance="outlined" class="invite-card">
        <mat-card-header>
          <mat-card-title role="heading" aria-level="2">Confirm household access</mat-card-title>
        </mat-card-header>
        <mat-card-content>
          <p>
            Your invitation was claimed. Your code is no longer needed. Confirm your household
            access below without submitting the invite again.
          </p>
        </mat-card-content>
        <mat-card-actions>
          @if (auth.signedOut()) {
            <a mat-flat-button color="primary" [href]="signInHref" (click)="signIn($event)"
              >Sign in with Microsoft</a
            >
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
                Sign in with the account your invitation was sent to. After signing in you will
                return here to enter your one-time invite code and choose your display alias.
              </p>
            </mat-card-content>
            <mat-card-actions>
              <a mat-flat-button color="primary" [href]="signInHref" (click)="signIn($event)"
                >Sign in with Microsoft</a
              >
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
                {{ auth.errorMessage() }} We need to confirm your sign-in session before you can
                claim an invitation. Retry the session first.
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
            <mat-card-header>
              <mat-card-title role="heading" aria-level="2">Claim your invitation</mat-card-title>
            </mat-card-header>
            <mat-card-content>
              <p class="invite-lead">
                Joining a Circle of Care gives you a place to add memories and see the moments your
                family is keeping. You only need two things: the invitation code from the household
                owner and the display alias your family will recognize.
              </p>
              <mw-journey-steps
                class="invite-steps"
                label="How claiming works"
                [steps]="inviteSteps"
              />
              @if (requiresSignIn()) {
                <div class="invite-recovery">
                  <a mat-stroked-button [href]="signInHref" (click)="signIn($event)"
                    >Sign in again</a
                  >
                </div>
              }
              <form (ngSubmit)="claim()" class="invite-form" novalidate>
                <mat-form-field appearance="outline">
                  <mat-label>Invitation code</mat-label>
                  <input
                    matInput
                    name="code"
                    [(ngModel)]="code"
                    autocomplete="off"
                    autocapitalize="off"
                    spellcheck="false"
                    aria-describedby="invite-code-help"
                    required
                  />
                  <mat-hint id="invite-code-help">
                    Ask the household owner for your one-time code. It may look like FAMILY-123.
                  </mat-hint>
                </mat-form-field>

                <mat-form-field appearance="outline">
                  <mat-label>Display alias</mat-label>
                  <input
                    matInput
                    name="displayAlias"
                    [(ngModel)]="displayAlias"
                    autocomplete="off"
                    aria-describedby="display-alias-help"
                    required
                  />
                  <mat-hint id="display-alias-help">
                    This is how your name appears on memories, like Nana or Uncle Sam. You can use a
                    different alias for each chronicle later.
                  </mat-hint>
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
        max-width: 640px;
        min-width: 0;
        border: 1px solid var(--mw-border);
        border-radius: var(--mw-radius-card);
        background: var(--mw-surface);
        box-shadow: var(--mw-elevation-1);
      }
      .invite-lead {
        margin: 0 0 var(--mw-space-4);
        line-height: var(--mw-line-height-relaxed);
      }
      .invite-steps {
        display: block;
        margin-bottom: var(--mw-space-4);
      }
      .invite-form {
        display: flex;
        flex-direction: column;
        gap: 0.75rem;
      }
      .invite-form mat-form-field {
        width: 100%;
      }
      .invite-form button {
        min-height: var(--mw-touch-target);
      }
      .invite-recovery {
        margin-bottom: var(--mw-space-3);
      }
      mat-card-actions {
        display: flex;
        flex-wrap: wrap;
        gap: var(--mw-space-2);
        padding: var(--mw-space-4);
      }
      @media (max-width: 480px) {
        .invite-card {
          max-width: 100%;
        }
      }
    `,
  ],
})
export class InviteClaimComponent {
  readonly auth = inject(AuthService);
  private readonly session = inject(SessionContextService);
  private readonly router = inject(Router);
  readonly inviteSteps: readonly JourneyStep[] = [
    {
      title: 'Enter your invitation code',
      description: 'Use the one-time code the household owner shared with you.',
    },
    {
      title: 'Choose how your name appears',
      description: 'Pick a display alias your family will recognize, like Nana or Uncle Sam.',
    },
    {
      title: 'Confirm your household access',
      description: 'Once your membership is confirmed, we will open your family dashboard.',
    },
  ];
  code = '';
  displayAlias = '';
  readonly submitting = signal(false);
  readonly refreshing = signal(false);
  readonly requiresSignIn = signal(false);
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
    return this.auth.signInHref;
  }

  async signIn(event: Event): Promise<void> {
    event.preventDefault();
    const path =
      typeof window === 'undefined'
        ? '/invite'
        : `${window.location.pathname}${window.location.search}`;
    await this.auth.login(path || '/invite');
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
    this.requiresSignIn.set(false);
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
      this.requiresSignIn.set(errorStatus(err) === 401);
      this.statusTone.set('error');
      this.statusMessage.set(claimErrorMessage(err));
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
