import { ChangeDetectionStrategy, Component, OnInit, inject } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { MatToolbarModule } from '@angular/material/toolbar';
import { RouterLink, RouterLinkActive, RouterOutlet } from '@angular/router';
import { isOwnerRole } from '@memorywell/ts-lib-domain';
import { AuthService, SessionContextService } from '@memorywell/web-lib-auth';

@Component({
  selector: 'mw-root',
  standalone: true,
  imports: [RouterOutlet, RouterLink, RouterLinkActive, MatToolbarModule, MatButtonModule],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="shell-layout">
      <mat-toolbar class="shell-header">
        <a routerLink="/" class="brand">MemoryWell</a>

        <nav class="nav-links" aria-label="Main navigation">
          <a mat-button routerLink="/dashboard" routerLinkActive="active">Dashboard</a>
          <a mat-button routerLink="/timeline" routerLinkActive="active">Timeline</a>
          <a mat-button routerLink="/capture" routerLinkActive="active">Capture</a>
          <a mat-button routerLink="/chat" routerLinkActive="active">Prompter</a>
          @if (isOwner()) {
            <a mat-button routerLink="/review" routerLinkActive="active">Review</a>
            <a mat-button routerLink="/admin" routerLinkActive="active">Admin</a>
          }
        </nav>

        <span class="spacer"></span>

        <button mat-stroked-button type="button" (click)="session.toggleTheme()">
          {{ session.theme() === 'light' ? 'Dark' : 'Light' }}
        </button>

        @if (auth.principal(); as user) {
          <span class="user-badge"
            >{{ user.userDetails }} ({{ auth.currentRole() ?? 'Guest' }})</span
          >
        } @else {
          <a
            mat-flat-button
            color="primary"
            href="/.auth/login/aad?post_login_redirect_uri=/dashboard"
          >
            Sign in
          </a>
        }
      </mat-toolbar>

      <main class="shell-main" role="main">
        <router-outlet />
      </main>
    </div>
  `,
  styles: [
    `
      .shell-layout {
        min-height: 100%;
        display: flex;
        flex-direction: column;
      }
      .shell-header {
        background: var(--mw-surface);
        border-bottom: 1px solid var(--mw-border);
        gap: 0.75rem;
      }
      .brand {
        font-weight: 700;
        font-size: 1.2rem;
        color: var(--mw-primary);
        text-decoration: none;
        margin-right: 0.5rem;
      }
      .nav-links {
        display: flex;
        gap: 0.25rem;
        flex-wrap: wrap;
      }
      .nav-links a.active {
        background: var(--mw-surface-variant);
      }
      .spacer {
        flex: 1 1 auto;
      }
      .user-badge {
        font-size: 0.85rem;
        color: var(--mw-text-muted);
      }
      .shell-main {
        flex: 1;
        width: 100%;
        max-width: 1120px;
        margin: 0 auto;
        padding: 1.5rem 1rem;
        box-sizing: border-box;
      }
    `,
  ],
})
export class App implements OnInit {
  readonly auth = inject(AuthService);
  readonly session = inject(SessionContextService);

  ngOnInit(): void {
    void this.auth.loadSession();
  }

  isOwner(): boolean {
    return isOwnerRole(this.auth.currentRole());
  }
}
