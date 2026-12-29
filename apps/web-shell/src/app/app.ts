import {
  ChangeDetectionStrategy,
  Component,
  type ElementRef,
  HostListener,
  computed,
  effect,
  inject,
  signal,
  untracked,
  viewChild,
} from '@angular/core';
import { toSignal } from '@angular/core/rxjs-interop';
import {
  NavigationEnd,
  NavigationStart,
  Router,
  RouterLink,
  RouterLinkActive,
  RouterOutlet,
} from '@angular/router';
import { isRecipientRole } from '@memorywell/ts-lib-domain';
import {
  AuthService,
  SessionContextService,
  redirectForRouteGuard,
  routeGuardKindForPath,
} from '@memorywell/web-lib-auth';
import { filter, scan } from 'rxjs';
import { ChronicleSwitcherComponent } from './chronicle-switcher/chronicle-switcher.component';
import { NAV_ICON_PATHS, navigationForRole, overflowNavItems } from './navigation';
import { ReviewBadgeService } from './review-badge.service';
import { SessionGateComponent } from './session-gate/session-gate.component';
import { ShellReloadFallbackComponent } from './shell-reload-fallback.component';

function initialsFor(name: string): string {
  const words = name
    .trim()
    .split(/\s+/)
    .filter((word) => word.length > 0);
  if (words.length === 0) return '?';
  if (words.length === 1) return words[0].slice(0, 2).toUpperCase();
  return `${words[0][0]}${words.at(-1)?.[0] ?? ''}`.toUpperCase();
}

const MOON_ICON = 'M12 3a9 9 0 1 0 9 9c0-.46-.04-.92-.1-1.36a5.4 5.4 0 0 1-8.9-7.64Z';
const SUN_ICON =
  'M12 7a5 5 0 1 0 0 10 5 5 0 0 0 0-10zm0-5h0v3h0V2zm0 17h0v3h0v-3zM2 12h3v0H2zm17 0h3v0h-3zM4.93 4.93l2.12 2.12-2.12-2.12zm12.02 12.02 2.12 2.12-2.12-2.12zM4.93 19.07l2.12-2.12-2.12 2.12zm12.02-12.02 2.12-2.12-2.12 2.12z';
const SIGN_OUT_ICON =
  'M17 7l-1.41 1.41L18.17 11H8v2h10.17l-2.58 2.58L17 17l5-5-5-5zM4 5h8V3H4c-1.1 0-2 .9-2 2v14c0 1.1.9 2 2 2h8v-2H4V5z';

@Component({
  selector: 'mw-root',
  standalone: true,
  imports: [
    RouterOutlet,
    RouterLink,
    RouterLinkActive,
    ChronicleSwitcherComponent,
    SessionGateComponent,
    ShellReloadFallbackComponent,
  ],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <a class="skip-link" href="#main-content">Skip to main content</a>

    <div class="shell-layout" [class.shell-layout--member]="showNavigation()">
      <header class="shell-header">
        <a routerLink="/" class="brand" aria-label="MemoryWell home">MemoryWell</a>

        @if (showNavigation()) {
          <div
            class="chronicle-context"
            [attr.title]="'Current chronicle: ' + chronicleName()"
            [attr.aria-label]="'Current chronicle: ' + chronicleName()"
          >
            <span class="chronicle-label">Chronicle</span>
            @if (chronicles().length > 1) {
              @defer (when chronicles().length > 1) {
                <mw-chronicle-switcher
                  [chronicles]="chronicles()"
                  [activeChronicleId]="activeChronicleId()"
                  [activeChronicleName]="chronicleName()"
                  (chronicleSelected)="selectChronicle($event)"
                />
              } @placeholder {
                <span class="chronicle-name">{{ chronicleName() }}</span>
              } @error {
                <mw-shell-reload-fallback
                  [compact]="true"
                  title="Chronicle switcher unavailable"
                  [message]="'Current chronicle: ' + chronicleName()"
                />
              }
            } @else if (chronicles().length === 1) {
              <span class="chronicle-name">{{ chronicleName() }}</span>
            } @else {
              <span class="chronicle-empty">No chronicle selected</span>
              <a class="chronicle-link" routerLink="/dashboard">Choose</a>
            }
          </div>
        } @else {
          <span class="header-spacer"></span>
        }

        <div class="shell-controls" role="group" aria-label="Account and appearance">
          <button
            type="button"
            class="theme-toggle"
            [attr.aria-label]="themeToggleLabel()"
            (click)="session.toggleTheme()"
          >
            <svg class="control-icon" viewBox="0 0 24 24" aria-hidden="true" focusable="false">
              <path [attr.d]="themeIcon()" />
            </svg>
            <span class="control-label">{{ themeToggleText() }}</span>
          </button>

          @if (auth.principal(); as user) {
            <div class="user-badge" [attr.title]="user.userDetails + ' (' + roleLabel() + ')'">
              <span class="user-avatar" aria-hidden="true">{{ userInitials() }}</span>
              <span class="user-meta">
                <span class="user-name">{{ user.userDetails }}</span>
                <span class="user-role">{{ roleLabel() }}</span>
              </span>
            </div>
            @if (auth.isAuthenticated()) {
              <a
                class="mw-button mw-button--text sign-out-link"
                aria-label="Sign out"
                [href]="signOutHref"
                (click)="signOut($event)"
              >
                <svg class="control-icon" viewBox="0 0 24 24" aria-hidden="true" focusable="false">
                  <path [attr.d]="signOutIcon" />
                </svg>
                <span class="sign-out-label">Sign out</span>
              </a>
            }
          } @else if (auth.signedOut()) {
            <a
              class="mw-button mw-button--filled sign-in-button"
              [href]="auth.signInHref"
              (click)="auth.login('/dashboard'); $event.preventDefault()"
            >
              Sign in
            </a>
          }
        </div>
      </header>

      @if (showNavigation()) {
        <aside class="shell-sidebar" aria-label="Application navigation">
          <nav
            class="shell-nav"
            [class.shell-nav--with-overflow]="hasOverflow()"
            aria-label="Main navigation"
          >
            <ul class="nav-list">
              @for (item of navItems(); track item.path) {
                <li class="nav-item" [class.nav-item--secondary]="!item.mobilePrimary">
                  <a
                    class="nav-link"
                    [routerLink]="item.path"
                    routerLinkActive="is-active"
                    ariaCurrentWhenActive="page"
                    (click)="closeOverflow()"
                  >
                    <svg class="nav-icon" viewBox="0 0 24 24" aria-hidden="true" focusable="false">
                      <path [attr.d]="item.icon" />
                    </svg>
                    <span class="nav-label">{{ item.label }}</span>
                    @if (reviewBadgeCount(item.path); as count) {
                      <span class="nav-count" [attr.aria-label]="count + ' pending reviews'">{{
                        count
                      }}</span>
                    }
                  </a>
                </li>
              }
            </ul>

            @if (hasOverflow()) {
              <div class="nav-overflow" (focusout)="onOverflowFocusOut($event)">
                <button
                  #overflowToggle
                  type="button"
                  class="nav-more-toggle"
                  [class.is-active]="moreActive()"
                  aria-label="More navigation"
                  [attr.aria-controls]="overflowOpen() ? 'mobile-overflow-menu' : null"
                  [attr.aria-expanded]="overflowOpen()"
                  (click)="toggleOverflow()"
                >
                  <svg class="nav-icon" viewBox="0 0 24 24" aria-hidden="true" focusable="false">
                    <path [attr.d]="moreIcon" />
                  </svg>
                  <span class="nav-label">More</span>
                </button>

                @if (overflowOpen()) {
                  <div
                    id="mobile-overflow-menu"
                    class="nav-overflow-panel"
                    role="region"
                    aria-label="More navigation"
                  >
                    <ul class="overflow-list">
                      @for (item of overflowItems(); track item.path) {
                        <li>
                          <a
                            class="nav-link"
                            [routerLink]="item.path"
                            routerLinkActive="is-active"
                            ariaCurrentWhenActive="page"
                            (click)="closeOverflow()"
                          >
                            <svg
                              class="nav-icon"
                              viewBox="0 0 24 24"
                              aria-hidden="true"
                              focusable="false"
                            >
                              <path [attr.d]="item.icon" />
                            </svg>
                            <span class="nav-label">{{ item.label }}</span>
                            @if (reviewBadgeCount(item.path); as count) {
                              <span
                                class="nav-count"
                                [attr.aria-label]="count + ' pending reviews'"
                                >{{ count }}</span
                              >
                            }
                          </a>
                        </li>
                      }
                    </ul>
                  </div>
                }
              </div>
            }
          </nav>
        </aside>
      }

      <main id="main-content" class="shell-main" tabindex="-1">
        @if (showSessionGate() || remounting()) {
          @defer (on immediate) {
            <mw-session-gate />
          } @loading {
            <section class="session-gate shell-gate-loading" aria-live="polite" aria-busy="true">
              <p>Checking your session…</p>
            </section>
          } @placeholder {
            <section class="session-gate shell-gate-loading" aria-live="polite" aria-busy="true">
              <p>Checking your session…</p>
            </section>
          } @error {
            <mw-shell-reload-fallback
              title="Session controls unavailable"
              message="We could not load the session controls. Reload to try again."
            />
          }
        } @else {
          <router-outlet />
        }
      </main>
    </div>
  `,
})
export class App {
  readonly auth = inject(AuthService);
  readonly session = inject(SessionContextService);
  private readonly reviewBadge = inject(ReviewBadgeService);
  private readonly router = inject(Router);
  private readonly overflowToggle = viewChild<ElementRef<HTMLButtonElement>>('overflowToggle');

  readonly overflowOpen = signal(false);
  readonly moreIcon = NAV_ICON_PATHS.more;
  readonly signOutIcon = SIGN_OUT_ICON;
  readonly chronicles = this.session.chronicles;
  readonly activeChronicleId = this.session.activeChronicleId;

  readonly signOutHref = this.auth.signOutHref;

  async signOut(event: Event): Promise<void> {
    event.preventDefault();
    await this.auth.logout();
  }
  readonly isLockedRecipient = computed(
    () => this.auth.state() === 'ready' && isRecipientRole(this.auth.currentRole()),
  );
  readonly showNavigation = computed(
    () => this.auth.state() === 'ready' && !this.isLockedRecipient(),
  );
  readonly navItems = computed(() =>
    this.showNavigation() ? navigationForRole(this.auth.currentRole()) : [],
  );
  readonly overflowItems = computed(() => overflowNavItems(this.navItems()));
  readonly hasOverflow = computed(() => this.overflowItems().length > 0);
  readonly roleLabel = computed(() => {
    switch (this.auth.state()) {
      case 'ready':
        return this.auth.currentRole() ?? 'No household role';
      case 'setup_required':
        return 'Initial setup';
      case 'unassigned':
        return 'Awaiting invite';
      case 'error':
        return 'Session unavailable';
      default:
        return 'Guest';
    }
  });
  readonly chronicleName = computed(
    () => this.session.activeChronicle()?.name ?? 'No chronicle selected',
  );
  readonly userInitials = computed(() => initialsFor(this.auth.principal()?.userDetails ?? ''));
  readonly themeToggleLabel = computed(() =>
    this.session.theme() === 'light' ? 'Switch to dark theme' : 'Switch to light theme',
  );
  readonly themeToggleText = computed(() => (this.session.theme() === 'light' ? 'Dark' : 'Light'));
  readonly themeIcon = computed(() => (this.session.theme() === 'light' ? MOON_ICON : SUN_ICON));

  private readonly initialNavigationState = {
    settled: this.initialRouteUrl(),
    pending: null as string | null,
    hasSettled: false,
  };
  private readonly navigationState = toSignal(
    this.router.events.pipe(
      filter(
        (event): event is NavigationEnd | NavigationStart =>
          event instanceof NavigationEnd || event instanceof NavigationStart,
      ),
      scan((state, event) => {
        if (event instanceof NavigationEnd) {
          return { settled: event.urlAfterRedirects, pending: null, hasSettled: true };
        }
        if (state.hasSettled) return state;
        return { ...state, pending: event.url };
      }, this.initialNavigationState),
    ),
    { initialValue: this.initialNavigationState },
  );
  private readonly currentUrl = computed(() => {
    const state = this.navigationState();
    return state.hasSettled ? state.settled : (state.pending ?? state.settled);
  });

  readonly moreActive = computed(() =>
    this.overflowItems().some((item) => this.currentUrl().startsWith(item.path)),
  );

  private readonly currentPath = computed(() => this.currentUrl().split(/[?#]/, 1)[0] ?? '');
  private readonly isInviteRoute = computed(
    () => this.currentPath() === '/invite' || this.currentPath().startsWith('/invite/'),
  );
  private readonly protectedRouteKind = computed(() => routeGuardKindForPath(this.currentUrl()));
  private readonly routeRedirect = computed(() => {
    const kind = this.protectedRouteKind();
    if (!kind || this.auth.state() !== 'ready') return null;
    return redirectForRouteGuard(this.auth, kind);
  });
  private readyRouteContext: string | null = null;
  readonly remounting = signal(false);

  readonly showSessionGate = computed(() => {
    if (this.isInviteRoute()) return false;
    const state = this.auth.state();
    if (state === 'error' || state === 'setup_required' || state === 'unassigned') return true;
    if (!this.protectedRouteKind()) return false;
    if (state === 'ready') return this.routeRedirect() !== null;
    return state === 'loading' || state === 'signed_out';
  });

  constructor() {
    void this.auth.ensureSessionLoaded();
    effect(() => {
      const state = this.auth.state();
      const kind = this.protectedRouteKind();
      if (state !== 'ready') {
        this.readyRouteContext = null;
        if (state === 'signed_out' && kind) {
          untracked(() => {
            void this.router.navigateByUrl('/', { replaceUrl: true });
          });
        }
        return;
      }
      if (!kind) {
        this.readyRouteContext = null;
        return;
      }
      const redirect = redirectForRouteGuard(this.auth, kind);
      if (redirect) {
        this.readyRouteContext = null;
        untracked(() => {
          void this.router.navigateByUrl(redirect, { replaceUrl: true });
        });
        return;
      }
      const context = this.readySessionContext();
      const previous = this.readyRouteContext;
      this.readyRouteContext = context;
      if (previous !== null && previous !== context) {
        this.remounting.set(true);
        queueMicrotask(() => {
          this.remounting.set(false);
        });
      }
    });
  }

  private initialRouteUrl(): string {
    if (typeof window !== 'undefined' && window.location?.pathname) {
      return `${window.location.pathname}${window.location.search}`;
    }
    return this.router.url;
  }

  private readySessionContext(): string {
    const principal = this.auth.principal();
    const membership = this.auth.activeMembership();
    return [
      principal?.identityProvider ?? '',
      principal?.userId ?? '',
      this.session.activeHouseholdId() ?? '',
      membership?.contributorId ?? '',
      membership?.role ?? '',
    ].join('|');
  }

  selectChronicle(chronicleId: string): void {
    if (!this.chronicles().some((chronicle) => chronicle.id === chronicleId)) return;
    this.session.selectChronicle(chronicleId);
  }

  reviewBadgeCount(path: string): number | null {
    const count = this.reviewBadge.pendingCount();
    return path === '/review' && count > 0 ? count : null;
  }

  toggleOverflow(): void {
    this.overflowOpen.update((open) => !open);
  }

  closeOverflow(): void {
    this.overflowOpen.set(false);
  }

  onOverflowFocusOut(event: FocusEvent): void {
    if (!this.overflowOpen()) return;
    const container = event.currentTarget as HTMLElement | null;
    const next = event.relatedTarget;
    if (container && next instanceof Node && container.contains(next)) {
      return;
    }
    this.closeOverflow();
  }

  @HostListener('document:keydown.escape')
  onEscape(): void {
    if (!this.overflowOpen()) return;
    this.closeOverflow();
    this.overflowToggle()?.nativeElement.focus();
  }

  @HostListener('document:click', ['$event'])
  onDocumentClick(event: MouseEvent): void {
    if (!this.overflowOpen()) return;
    const target = event.target;
    if (target instanceof Element && target.closest('.nav-overflow')) {
      return;
    }
    this.closeOverflow();
  }
}
