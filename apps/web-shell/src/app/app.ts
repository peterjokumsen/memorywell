import { ChangeDetectionStrategy, Component, computed, inject } from '@angular/core';
import { RouterLink, RouterOutlet } from '@angular/router';
import { AuthService, SessionContextService } from '@memorywell/web-lib-auth';
import { ShellNavComponent } from './shell-nav.component';

@Component({
  selector: 'mw-root',
  standalone: true,
  imports: [RouterOutlet, RouterLink, ShellNavComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <a class="skip-link" href="#main-content">Skip to main content</a>
    <div class="shell-layout">
      <header class="shell-header">
        <a routerLink="/" class="brand" aria-label="MemoryWell home">MemoryWell</a>

        @if (auth.isAuthenticated()) {
          <div
            class="chronicle-context"
            [attr.aria-label]="'Current chronicle: ' + chronicleName()"
          >
            <span class="chronicle-context__label">Chronicle</span>
            <span class="chronicle-context__name" [attr.title]="chronicleName()">{{
              chronicleName()
            }}</span>
          </div>
        } @else {
          <span class="shell-header__spacer"></span>
        }

        <div class="shell-controls" role="group" aria-label="Account and appearance">
          <button
            type="button"
            class="shell-icon-button"
            [attr.aria-label]="themeActionLabel()"
            [attr.title]="themeActionLabel()"
            (click)="session.toggleTheme()"
          >
            @if (session.theme() === 'light') {
              <svg
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                stroke-width="1.8"
                stroke-linecap="round"
                stroke-linejoin="round"
                aria-hidden="true"
              >
                <path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z" />
              </svg>
            } @else {
              <svg
                viewBox="0 0 24 24"
                fill="none"
                stroke="currentColor"
                stroke-width="1.8"
                stroke-linecap="round"
                stroke-linejoin="round"
                aria-hidden="true"
              >
                <circle cx="12" cy="12" r="4" />
                <path d="M12 2v2" />
                <path d="M12 20v2" />
                <path d="M4.93 4.93l1.41 1.41" />
                <path d="M17.66 17.66l1.41 1.41" />
                <path d="M2 12h2" />
                <path d="M20 12h2" />
                <path d="M6.34 17.66l-1.41 1.41" />
                <path d="M19.07 4.93l-1.41 1.41" />
              </svg>
            }
          </button>

          @if (auth.principal(); as user) {
            <span
              class="user-badge"
              [attr.title]="user.userDetails + ' (' + roleLabel() + ')'"
              [attr.aria-label]="user.userDetails + ', ' + roleLabel()"
            >
              <span class="user-badge__name">{{ user.userDetails }}</span>
              <span class="user-badge__role">{{ roleLabel() }}</span>
            </span>
          } @else {
            <a class="shell-sign-in" href="/.auth/login/aad?post_login_redirect_uri=/dashboard">
              Sign in
            </a>
          }
        </div>
      </header>

      <div class="shell-body">
        <mw-shell-nav />
        <main class="shell-main" id="main-content" role="main" tabindex="-1">
          <router-outlet />
        </main>
      </div>
    </div>
  `,
  styles: [
    `
      :host {
        display: block;
        min-height: 100%;
      }
      .skip-link {
        position: absolute;
        left: 0.75rem;
        top: -100px;
        z-index: 100;
        padding: 0.5rem 0.75rem;
        border-radius: 8px;
        background: var(--mw-primary);
        color: var(--mw-surface);
        font-weight: 600;
      }
      .skip-link:focus {
        top: 0.75rem;
      }
      .shell-layout {
        min-height: 100vh;
        min-height: 100dvh;
        display: flex;
        flex-direction: column;
        min-width: 0;
      }
      .shell-header {
        position: sticky;
        top: 0;
        z-index: 30;
        display: flex;
        align-items: center;
        gap: 0.75rem 1rem;
        min-height: 64px;
        padding: 0.5rem 1.25rem;
        box-sizing: border-box;
        background: var(--mw-surface);
        border-bottom: 1px solid var(--mw-border);
        min-width: 0;
      }
      .brand {
        flex: 0 0 auto;
        font-weight: 700;
        font-size: 1.2rem;
        color: var(--mw-primary);
        text-decoration: none;
        border-radius: 6px;
      }
      .brand:focus-visible {
        outline: 3px solid var(--mw-primary);
        outline-offset: 3px;
      }
      .shell-header__spacer {
        flex: 1 1 auto;
      }
      .chronicle-context {
        display: flex;
        align-items: center;
        gap: 0.5rem;
        min-width: 0;
        flex: 1 1 auto;
        overflow: hidden;
      }
      .chronicle-context__label {
        flex: 0 0 auto;
        font-size: 0.72rem;
        font-weight: 600;
        letter-spacing: 0.06em;
        text-transform: uppercase;
        color: var(--mw-text-muted);
      }
      .chronicle-context__name {
        min-width: 0;
        font-weight: 600;
        color: var(--mw-text);
        white-space: nowrap;
        overflow: hidden;
        text-overflow: ellipsis;
      }
      .shell-controls {
        display: flex;
        align-items: center;
        gap: 0.5rem;
        flex: 0 0 auto;
        margin-left: auto;
        padding: 0.25rem;
        border: 1px solid var(--mw-border);
        border-radius: 999px;
        background: var(--mw-bg);
        min-width: 0;
      }
      .shell-icon-button {
        display: inline-flex;
        align-items: center;
        justify-content: center;
        width: 40px;
        height: 40px;
        flex: 0 0 auto;
        padding: 0;
        border: 0;
        border-radius: 999px;
        background: transparent;
        color: var(--mw-text);
        cursor: pointer;
      }
      .shell-icon-button svg {
        width: 20px;
        height: 20px;
      }
      .shell-icon-button:hover {
        background: var(--mw-surface-variant);
      }
      .shell-icon-button:focus-visible,
      .shell-sign-in:focus-visible {
        outline: 3px solid var(--mw-primary);
        outline-offset: 2px;
      }
      .user-badge {
        display: flex;
        flex-direction: column;
        justify-content: center;
        min-width: 0;
        max-width: 180px;
        padding: 0 0.5rem;
        line-height: 1.15;
      }
      .user-badge__name {
        font-size: 0.82rem;
        font-weight: 600;
        color: var(--mw-text);
        white-space: nowrap;
        overflow: hidden;
        text-overflow: ellipsis;
      }
      .user-badge__role {
        font-size: 0.68rem;
        color: var(--mw-text-muted);
        white-space: nowrap;
        overflow: hidden;
        text-overflow: ellipsis;
      }
      .shell-sign-in {
        display: inline-flex;
        align-items: center;
        min-height: 40px;
        padding: 0 0.75rem;
        border-radius: 999px;
        color: var(--mw-primary);
        font-weight: 600;
        text-decoration: none;
        white-space: nowrap;
      }
      .shell-body {
        flex: 1 1 auto;
        display: flex;
        align-items: flex-start;
        min-width: 0;
      }
      .shell-main {
        flex: 1 1 auto;
        width: 100%;
        min-width: 0;
        max-width: 1120px;
        margin: 0 auto;
        padding: 1.5rem;
        box-sizing: border-box;
      }
      .shell-main:focus {
        outline: none;
      }

      @media (max-width: 767px) {
        .shell-header {
          position: static;
          flex-wrap: wrap;
          gap: 0.5rem;
          min-height: 56px;
          padding: 0.5rem 0.75rem;
        }
        .brand {
          font-size: 1.1rem;
        }
        .chronicle-context {
          order: 3;
          flex: 1 0 100%;
          max-width: 100%;
        }
        .shell-controls {
          gap: 0.25rem;
        }
        .shell-icon-button {
          width: 44px;
          height: 44px;
        }
        .user-badge {
          max-width: 28vw;
          padding: 0 0.35rem;
        }
        .user-badge__role {
          display: none;
        }
        .shell-sign-in {
          min-height: 44px;
          padding: 0 0.65rem;
        }
        .shell-body {
          flex-direction: column;
        }
        .shell-main {
          padding: 1rem 1rem calc(88px + env(safe-area-inset-bottom));
        }
      }
    `,
  ],
})
export class App {
  readonly auth = inject(AuthService);
  readonly session = inject(SessionContextService);

  readonly roleLabel = computed(() => this.auth.currentRole() ?? 'Guest');
  readonly chronicleName = computed(
    () => this.session.activeChronicle()?.name ?? 'No chronicle selected',
  );
  readonly themeActionLabel = computed(() =>
    this.session.theme() === 'light' ? 'Switch to dark theme' : 'Switch to light theme',
  );
}
