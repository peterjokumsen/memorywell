import { ChangeDetectionStrategy, Component, inject, isDevMode } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { MatCardModule } from '@angular/material/card';
import { RouterLink } from '@angular/router';
import { canContribute, isRecipientRole } from '@memorywell/ts-lib-domain';
import { AuthService } from '@memorywell/web-lib-auth';
import { PageHeaderComponent } from '@memorywell/web-lib-ui';

@Component({
  selector: 'mw-landing-page',
  standalone: true,
  imports: [RouterLink, MatButtonModule, MatCardModule, PageHeaderComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <mw-page-header
      title="MemoryWell"
      subtitle="A Circle of Care time-capsule for family memories and milestones."
    />

    <div class="landing-grid">
      <mat-card appearance="outlined" class="landing-card">
        <mat-card-header>
          <mat-card-title>Preserve Every Milestone</mat-card-title>
        </mat-card-header>
        <mat-card-content>
          <p>
            Invite grandparents, aunts, uncles, and close friends to share text, photos, and voice
            memories into your child's chronicle.
          </p>
        </mat-card-content>
        <mat-card-actions>
          @if (auth.isAuthenticated()) {
            @if (isRecipientRole(auth.currentRole())) {
              <a mat-flat-button color="primary" routerLink="/locked">View chronicle status</a>
            } @else {
              <a mat-flat-button color="primary" routerLink="/dashboard">Open Dashboard</a>
              @if (canContribute(auth.currentRole())) {
                <a mat-stroked-button routerLink="/capture">Capture a Memory</a>
              }
            }
          } @else {
            <a
              mat-flat-button
              color="primary"
              href="/.auth/login/aad?post_login_redirect_uri=/dashboard"
            >
              Sign in with Microsoft
            </a>
            @if (showDevIdentity) {
              <button mat-stroked-button type="button" (click)="useDevIdentity()">
                Continue as Dev Owner
              </button>
            }
          }
        </mat-card-actions>
      </mat-card>
    </div>
  `,
  styles: [
    `
      .landing-grid {
        display: grid;
        gap: 1.5rem;
        max-width: 720px;
      }
      .landing-card {
        border-radius: var(--mw-radius-card);
        padding: 0.5rem;
      }
      mat-card-actions {
        display: flex;
        gap: 0.75rem;
        padding: 1rem;
      }
    `,
  ],
})
export class LandingPageComponent {
  readonly auth = inject(AuthService);
  readonly showDevIdentity = isDevMode();
  readonly canContribute = canContribute;
  readonly isRecipientRole = isRecipientRole;

  useDevIdentity(): void {
    this.auth.setDevIdentity('dev-owner-1', 'Dev Parent', 'Owner');
  }
}
