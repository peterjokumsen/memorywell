import { ChangeDetectionStrategy, Component, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatCardModule } from '@angular/material/card';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { Router, RouterLink } from '@angular/router';
import { defaultBffClient, toUserFacingMessage } from '@memorywell/ts-lib-api-client';
import { AuthService } from '@memorywell/web-lib-auth';
import {
  JourneyStepsComponent,
  LoadingStateComponent,
  StatusBannerComponent,
  type JourneyStep,
} from '@memorywell/web-lib-ui';

@Component({
  selector: 'mw-session-gate',
  standalone: true,
  imports: [
    FormsModule,
    MatButtonModule,
    MatCardModule,
    MatFormFieldModule,
    MatInputModule,
    RouterLink,
    JourneyStepsComponent,
    LoadingStateComponent,
    StatusBannerComponent,
  ],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <section class="session-gate" aria-live="polite" [attr.aria-busy]="auth.loading()">
      @switch (auth.state()) {
        @case ('loading') {
          <div class="session-width">
            <mw-loading-state
              title="Checking your session…"
              description="We're confirming which family household this account can open."
            />
          </div>
        }
        @case ('setup_required') {
          <mat-card appearance="outlined" class="session-card">
            <mat-card-header>
              <mat-card-title role="heading" aria-level="2">Set up your household</mat-card-title>
            </mat-card-header>
            <mat-card-content>
              <p class="session-lead">
                Welcome to MemoryWell. You're signed in as the designated owner for this family
                space. Start with a name for your household, then you can add a child's chronicle
                and invite relatives.
              </p>
              <mw-journey-steps
                class="session-steps"
                label="Setting up your household"
                [steps]="setupSteps"
              />
              <mw-status-banner [message]="message()" [tone]="tone()" />
              <form class="setup-form" (ngSubmit)="createHousehold()" novalidate>
                <mat-form-field appearance="outline">
                  <mat-label>Household name</mat-label>
                  <input
                    matInput
                    name="householdName"
                    autocomplete="organization"
                    [(ngModel)]="householdName"
                    [disabled]="submitting()"
                    aria-describedby="household-name-help"
                    required
                  />
                  <mat-hint id="household-name-help">
                    This is the family name shown in MemoryWell, like The Hansen Family.
                  </mat-hint>
                </mat-form-field>
                <button mat-flat-button color="primary" type="submit" [disabled]="submitting()">
                  {{ submitting() ? 'Creating household…' : 'Create household' }}
                </button>
              </form>
            </mat-card-content>
            <mat-card-actions>
              <a mat-button [href]="signOutHref" (click)="signOut($event)">Sign out</a>
            </mat-card-actions>
          </mat-card>
        }
        @case ('unassigned') {
          <mat-card appearance="outlined" class="session-card">
            <mat-card-header>
              <mat-card-title role="heading" aria-level="2"
                >Awaiting a household invitation</mat-card-title
              >
            </mat-card-header>
            <mat-card-content>
              <p class="session-lead">
                You're signed in as
                <strong>{{ auth.principal()?.userDetails ?? 'this account' }}</strong>, but this
                account isn't linked to a family household yet. A household owner needs to invite
                you, or you can claim an invitation code you've already received.
              </p>
              <mw-journey-steps
                class="session-steps"
                label="Joining your family household"
                [steps]="inviteSteps"
              />
              <mw-status-banner [message]="message()" [tone]="tone()" />
            </mat-card-content>
            <mat-card-actions>
              <a mat-flat-button color="primary" routerLink="/invite">Claim an invitation</a>
              <a mat-button [href]="signOutHref" (click)="signOut($event)">Sign out</a>
            </mat-card-actions>
          </mat-card>
        }
        @case ('error') {
          <mat-card appearance="outlined" class="session-card">
            <mat-card-header>
              <mat-card-title role="heading" aria-level="2">Session unavailable</mat-card-title>
            </mat-card-header>
            <mat-card-content>
              <p class="session-lead">
                {{ auth.errorMessage() }} Your sign-in may have expired, or the service may be
                temporarily unavailable. Retry your session first; if that doesn't work, sign in
                again.
              </p>
              <mw-status-banner [message]="message()" [tone]="tone()" />
            </mat-card-content>
            <mat-card-actions>
              <button
                mat-flat-button
                color="primary"
                type="button"
                [disabled]="retrying()"
                (click)="retrySession()"
              >
                {{ retrying() ? 'Retrying…' : 'Retry session' }}
              </button>
              <a mat-stroked-button [href]="signInHref" (click)="signIn($event)">Sign in again</a>
              <a mat-button [href]="signOutHref" (click)="signOut($event)">Sign out</a>
            </mat-card-actions>
          </mat-card>
        }
        @default {
          <div class="session-width">
            <mw-loading-state
              title="Checking your access…"
              description="Confirming your family household access."
            />
          </div>
        }
      }
    </section>
  `,
  styles: [
    `
      .session-gate {
        display: flex;
        justify-content: center;
        padding: var(--mw-space-6) var(--mw-space-4);
      }
      .session-width,
      .session-card {
        width: 100%;
        max-width: 620px;
        min-width: 0;
      }
      .session-card {
        border-radius: var(--mw-radius-card);
      }
      .session-lead {
        margin: 0 0 var(--mw-space-4);
        color: var(--mw-text);
        line-height: var(--mw-line-height-relaxed);
      }
      .session-steps {
        display: block;
        margin-bottom: var(--mw-space-4);
      }
      .setup-form {
        display: flex;
        flex-direction: column;
        gap: 0.75rem;
        margin-top: var(--mw-space-4);
      }
      .setup-form mat-form-field {
        width: 100%;
      }
      mat-card-actions {
        display: flex;
        flex-wrap: wrap;
        gap: var(--mw-space-2);
        padding: var(--mw-space-4);
      }
      @media (max-width: 480px) {
        .session-gate {
          padding: var(--mw-space-3) var(--mw-space-2);
        }
      }
    `,
  ],
})
export class SessionGateComponent {
  readonly auth = inject(AuthService);
  private readonly router = inject(Router);
  readonly signOutHref = this.auth.signOutHref;
  readonly signInHref = this.auth.signInHref;

  async signOut(event: Event): Promise<void> {
    event.preventDefault();
    await this.auth.logout();
  }

  async signIn(event: Event): Promise<void> {
    event.preventDefault();
    await this.auth.login('/dashboard');
  }

  readonly setupSteps: readonly JourneyStep[] = [
    {
      title: 'Name your household',
      description: 'Give your family space a name you will recognize later.',
    },
    {
      title: "Add a child's chronicle",
      description: 'Create a keepsake for each child after your household is ready.',
    },
    {
      title: 'Invite your Circle of Care',
      description: 'Share an invitation code so relatives can contribute memories.',
    },
  ];

  readonly inviteSteps: readonly JourneyStep[] = [
    {
      title: 'Check your invitation',
      description: 'A household owner shares a one-time invitation code with you.',
    },
    {
      title: 'Claim it with a display alias',
      description: 'Choose how your name appears on memories, like Nana or Uncle Sam.',
    },
    {
      title: 'Open your family’s chronicles',
      description: 'Your permitted household opens after your membership is confirmed.',
    },
  ];

  householdName = '';
  readonly submitting = signal(false);
  readonly retrying = signal(false);
  readonly message = signal<string | null>(null);
  readonly tone = signal<'info' | 'success' | 'error'>('error');

  async createHousehold(): Promise<void> {
    if (this.auth.state() !== 'setup_required' || !this.auth.canInitializeHousehold()) {
      this.tone.set('error');
      this.message.set(
        'This account cannot create a household directly. Claim an invitation, or ask a household owner for help.',
      );
      return;
    }
    const name = this.householdName.trim();
    if (!name) {
      this.tone.set('error');
      this.message.set('Enter a household name to continue.');
      return;
    }
    if (this.submitting()) return;
    this.submitting.set(true);
    this.message.set(null);
    try {
      await defaultBffClient.createHousehold(name);
      await this.auth.loadSession();
      if (this.auth.state() === 'ready') {
        await this.router.navigateByUrl('/dashboard');
        return;
      }
      this.tone.set('error');
      this.message.set(
        'Your household was created, but we could not confirm your session. Please retry.',
      );
    } catch (err) {
      await this.auth.loadSession();
      if (this.auth.state() === 'ready') {
        await this.router.navigateByUrl('/dashboard');
        return;
      }
      this.tone.set('error');
      this.message.set(
        toUserFacingMessage(err, 'We could not create your household. Please try again.'),
      );
    } finally {
      this.submitting.set(false);
    }
  }

  async retrySession(): Promise<void> {
    if (this.retrying()) return;
    this.retrying.set(true);
    this.message.set(null);
    try {
      await this.auth.loadSession();
    } finally {
      this.retrying.set(false);
    }
  }
}
