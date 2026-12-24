import { ChangeDetectionStrategy, Component, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { MatButtonModule } from '@angular/material/button';
import { MatCardModule } from '@angular/material/card';
import { MatFormFieldModule } from '@angular/material/form-field';
import { MatInputModule } from '@angular/material/input';
import { Router, RouterLink } from '@angular/router';
import { defaultBffClient, toUserFacingMessage } from '@memorywell/ts-lib-api-client';
import { AuthService } from '@memorywell/web-lib-auth';
import { StatusBannerComponent } from '@memorywell/web-lib-ui';

const SIGN_OUT_HREF = '/.auth/logout?post_logout_redirect_uri=/';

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
    StatusBannerComponent,
  ],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <section class="session-gate" aria-live="polite">
      @switch (auth.state()) {
        @case ('loading') {
          <mat-card appearance="outlined" class="session-card">
            <mat-card-content>Checking your session…</mat-card-content>
          </mat-card>
        }
        @case ('setup_required') {
          <mat-card appearance="outlined" class="session-card">
            <mat-card-header>
              <mat-card-title role="heading" aria-level="2">Set up your household</mat-card-title>
            </mat-card-header>
            <mat-card-content>
              <p>
                You're signed in as the designated owner for this MemoryWell instance. Create your
                household to begin; you can add chronicles and invitations afterward.
              </p>
              <mw-status-banner [message]="message()" [tone]="tone()" />
              <form class="setup-form" (ngSubmit)="createHousehold()">
                <mat-form-field appearance="outline">
                  <mat-label>Household name</mat-label>
                  <input
                    matInput
                    name="householdName"
                    autocomplete="organization"
                    [(ngModel)]="householdName"
                    [disabled]="submitting()"
                    required
                  />
                </mat-form-field>
                <button mat-flat-button color="primary" type="submit" [disabled]="submitting()">
                  {{ submitting() ? 'Creating household…' : 'Create household' }}
                </button>
              </form>
            </mat-card-content>
            <mat-card-actions>
              <a mat-button [href]="signOutHref">Sign out</a>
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
              <p>
                You're signed in as
                <strong>{{ auth.principal()?.userDetails ?? 'this account' }}</strong>, but this
                identity is not linked to a household yet. Ask a household owner for an invitation,
                or claim one you have received.
              </p>
              <mw-status-banner [message]="message()" [tone]="tone()" />
            </mat-card-content>
            <mat-card-actions>
              <a mat-flat-button color="primary" routerLink="/invite">Claim an invitation</a>
              <a mat-button [href]="signOutHref">Sign out</a>
            </mat-card-actions>
          </mat-card>
        }
        @case ('error') {
          <mat-card appearance="outlined" class="session-card">
            <mat-card-header>
              <mat-card-title role="heading" aria-level="2">Session unavailable</mat-card-title>
            </mat-card-header>
            <mat-card-content>
              <p>
                {{ auth.errorMessage() }} Your session may have expired, or the service may be
                temporarily unavailable.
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
              <a mat-button [href]="signOutHref">Sign out</a>
            </mat-card-actions>
          </mat-card>
        }
        @default {
          <mat-card appearance="outlined" class="session-card">
            <mat-card-content>Checking your access…</mat-card-content>
          </mat-card>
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
      .session-card {
        width: 100%;
        max-width: 540px;
        min-width: 0;
        border-radius: var(--mw-radius-card);
      }
      .setup-form {
        display: flex;
        flex-direction: column;
        gap: 1rem;
        margin-top: 1rem;
      }
      .setup-form mat-form-field {
        width: 100%;
      }
    `,
  ],
})
export class SessionGateComponent {
  readonly auth = inject(AuthService);
  private readonly router = inject(Router);
  readonly signOutHref = SIGN_OUT_HREF;

  householdName = '';
  readonly submitting = signal(false);
  readonly retrying = signal(false);
  readonly message = signal<string | null>(null);
  readonly tone = signal<'info' | 'success' | 'error'>('error');

  async createHousehold(): Promise<void> {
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
