import {
  ChangeDetectionStrategy,
  Component,
  ElementRef,
  Injector,
  afterNextRender,
  computed,
  inject,
  signal,
  viewChild,
} from '@angular/core';
import { RouterLink, RouterLinkActive } from '@angular/router';
import { AuthService } from '@memorywell/web-lib-auth';
import { MOBILE_PRIMARY_COUNT, NAV_ICON_PATHS, navItemsForRole, type NavIcon } from './navigation';

@Component({
  selector: 'mw-shell-nav',
  standalone: true,
  imports: [RouterLink, RouterLinkActive],
  changeDetection: ChangeDetectionStrategy.OnPush,
  host: {
    '(document:keydown.escape)': 'onEscape($event)',
    '(document:keydown.arrowdown)': 'onArrow($event, 1)',
    '(document:keydown.arrowup)': 'onArrow($event, -1)',
  },
  template: `
    @if (navItems().length > 0) {
      <nav class="shell-nav" aria-label="Main navigation">
        <div class="nav-list">
          @for (item of navItems(); track item.route; let i = $index) {
            <a
              class="nav-link"
              [class.nav-link--overflow]="i >= mobilePrimaryCount"
              [routerLink]="item.route"
              routerLinkActive="active"
              ariaCurrentWhenActive="page"
              [attr.aria-label]="item.label"
              [attr.title]="item.label"
              (click)="closeMenu()"
            >
              <span class="nav-icon" aria-hidden="true">
                <svg
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  stroke-width="1.8"
                  stroke-linecap="round"
                  stroke-linejoin="round"
                >
                  @for (path of iconPath(item.icon); track path) {
                    <path [attr.d]="path" />
                  }
                </svg>
              </span>
              <span class="nav-label">{{ item.label }}</span>
            </a>
          }
        </div>

        @if (overflowItems().length > 0) {
          <div class="nav-more">
            <button
              #moreButton
              type="button"
              class="nav-more-button"
              [class.active]="menuOpen()"
              aria-haspopup="menu"
              [attr.aria-expanded]="menuOpen()"
              aria-controls="shell-overflow-menu"
              aria-label="More navigation"
              title="More"
              (click)="toggleMenu()"
            >
              <span class="nav-icon" aria-hidden="true">
                <svg
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  stroke-width="2.5"
                  stroke-linecap="round"
                  stroke-linejoin="round"
                >
                  <path d="M5 12h.01" />
                  <path d="M12 12h.01" />
                  <path d="M19 12h.01" />
                </svg>
              </span>
              <span class="nav-label">More</span>
            </button>
          </div>
        }
      </nav>

      @if (menuOpen()) {
        <button
          type="button"
          class="nav-overflow-backdrop"
          aria-label="Close navigation menu"
          (click)="closeMenu(true)"
        ></button>
        <div
          #overflowPanel
          id="shell-overflow-menu"
          class="nav-overflow-panel"
          role="menu"
          aria-label="More navigation"
        >
          @for (item of overflowItems(); track item.route) {
            <a
              class="nav-overflow-link"
              role="menuitem"
              [routerLink]="item.route"
              routerLinkActive="active"
              ariaCurrentWhenActive="page"
              (click)="closeMenu()"
            >
              <span class="nav-icon" aria-hidden="true">
                <svg
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  stroke-width="1.8"
                  stroke-linecap="round"
                  stroke-linejoin="round"
                >
                  @for (path of iconPath(item.icon); track path) {
                    <path [attr.d]="path" />
                  }
                </svg>
              </span>
              <span>{{ item.label }}</span>
            </a>
          }
        </div>
      }
    }
  `,
  styles: [
    `
      :host {
        display: block;
        flex: 0 0 240px;
        width: 240px;
        min-width: 0;
        background: var(--mw-surface);
        border-right: 1px solid var(--mw-border);
      }
      .shell-nav {
        position: sticky;
        top: 64px;
        align-self: flex-start;
        height: calc(100vh - 64px);
        overflow-y: auto;
        padding: 0.75rem 0.5rem;
        box-sizing: border-box;
      }
      .nav-list {
        display: flex;
        flex-direction: column;
        gap: 0.25rem;
      }
      .nav-link,
      .nav-more-button {
        position: relative;
        display: flex;
        align-items: center;
        gap: 0.75rem;
        min-height: 44px;
        padding: 0.5rem 0.75rem;
        border: 0;
        border-radius: 12px;
        background: transparent;
        color: var(--mw-text);
        font: inherit;
        font-weight: 500;
        text-decoration: none;
        cursor: pointer;
        box-sizing: border-box;
      }
      .nav-link:hover,
      .nav-more-button:hover {
        background: var(--mw-surface-variant);
      }
      .nav-link.active,
      .nav-more-button.active {
        background: var(--mw-surface-variant);
        color: var(--mw-primary);
        font-weight: 700;
      }
      .nav-link.active::before {
        content: '';
        position: absolute;
        left: 0;
        top: 0.5rem;
        bottom: 0.5rem;
        width: 4px;
        border-radius: 0 4px 4px 0;
        background: var(--mw-primary);
      }
      .nav-link:focus-visible,
      .nav-more-button:focus-visible,
      .nav-overflow-link:focus-visible,
      .nav-overflow-backdrop:focus-visible {
        outline: 3px solid var(--mw-primary);
        outline-offset: 2px;
      }
      .nav-icon {
        display: inline-flex;
        align-items: center;
        justify-content: center;
        width: 24px;
        height: 24px;
        flex: 0 0 auto;
      }
      .nav-icon svg {
        width: 22px;
        height: 22px;
      }
      .nav-label {
        min-width: 0;
        overflow-wrap: anywhere;
      }
      .nav-more,
      .nav-overflow-backdrop,
      .nav-overflow-panel {
        display: none;
      }

      @media (max-width: 1023px) and (min-width: 768px) {
        :host {
          flex-basis: 88px;
          width: 88px;
        }
        .shell-nav {
          padding: 0.75rem 0.375rem;
        }
        .nav-link {
          flex-direction: column;
          justify-content: center;
          gap: 0.25rem;
          padding: 0.375rem 0.25rem;
          min-height: 60px;
          text-align: center;
        }
        .nav-label {
          font-size: 0.7rem;
          line-height: 1.1;
          white-space: normal;
        }
        .nav-link.active::before {
          left: 0;
          top: 0.375rem;
          bottom: 0.375rem;
        }
      }

      @media (max-width: 767px) {
        :host {
          position: fixed;
          inset: auto 0 0 0;
          z-index: 40;
          width: 100%;
          flex-basis: auto;
          border-right: 0;
          border-top: 1px solid var(--mw-border);
          padding-bottom: env(safe-area-inset-bottom);
          box-shadow: 0 -2px 12px rgba(0, 0, 0, 0.08);
        }
        .shell-nav {
          position: static;
          display: flex;
          height: auto;
          padding: 0.25rem;
          overflow: visible;
        }
        .nav-list {
          flex: 3 1 0;
          min-width: 0;
          flex-direction: row;
          gap: 0;
          align-items: stretch;
        }
        .nav-link {
          flex: 1 1 0;
          min-width: 0;
          min-height: 56px;
          flex-direction: column;
          justify-content: center;
          gap: 0.125rem;
          padding: 0.25rem 0.125rem;
          border-radius: 10px;
          text-align: center;
        }
        .nav-link--overflow {
          display: none;
        }
        .nav-label {
          max-width: 100%;
          font-size: 0.68rem;
          line-height: 1.1;
          white-space: nowrap;
          overflow: hidden;
          text-overflow: ellipsis;
        }
        .nav-link.active::before {
          left: 25%;
          right: 25%;
          top: 0;
          bottom: auto;
          width: auto;
          height: 3px;
          border-radius: 0 0 3px 3px;
        }
        .nav-more {
          display: block;
          flex: 1 1 0;
          min-width: 0;
        }
        .nav-more-button .nav-label {
          max-width: 100%;
        }
        .nav-more-button {
          width: 100%;
          min-width: 0;
          min-height: 56px;
          flex-direction: column;
          justify-content: center;
          gap: 0.125rem;
          padding: 0.25rem 0.125rem;
          border-radius: 10px;
          text-align: center;
        }
        .nav-overflow-backdrop {
          display: block;
          position: fixed;
          inset: 0;
          z-index: 45;
          border: 0;
          padding: 0;
          background: rgba(0, 0, 0, 0.28);
          cursor: pointer;
        }
        .nav-overflow-panel {
          display: flex;
          flex-direction: column;
          gap: 0.25rem;
          position: fixed;
          left: 0.5rem;
          right: 0.5rem;
          bottom: calc(72px + env(safe-area-inset-bottom));
          z-index: 46;
          padding: 0.5rem;
          border: 1px solid var(--mw-border);
          border-radius: 16px;
          background: var(--mw-surface);
          box-shadow: 0 12px 32px rgba(0, 0, 0, 0.18);
          max-height: calc(100vh - 96px);
          overflow-y: auto;
        }
        .nav-overflow-link {
          display: flex;
          align-items: center;
          gap: 0.75rem;
          min-height: 48px;
          padding: 0.5rem 0.75rem;
          border-radius: 12px;
          color: var(--mw-text);
          font-weight: 500;
          text-decoration: none;
          box-sizing: border-box;
        }
        .nav-overflow-link:hover,
        .nav-overflow-link.active {
          background: var(--mw-surface-variant);
          color: var(--mw-primary);
          font-weight: 700;
        }
      }
    `,
  ],
})
export class ShellNavComponent {
  private readonly auth = inject(AuthService);
  private readonly injector = inject(Injector);

  readonly mobilePrimaryCount = MOBILE_PRIMARY_COUNT;
  readonly navItems = computed(() => navItemsForRole(this.auth.currentRole()));
  readonly overflowItems = computed(() => this.navItems().slice(MOBILE_PRIMARY_COUNT));
  readonly menuOpen = signal(false);

  private readonly moreButton = viewChild<ElementRef<HTMLButtonElement>>('moreButton');
  private readonly overflowPanel = viewChild<ElementRef<HTMLElement>>('overflowPanel');

  iconPath(icon: NavIcon): readonly string[] {
    return NAV_ICON_PATHS[icon];
  }

  toggleMenu(): void {
    const next = !this.menuOpen();
    this.menuOpen.set(next);
    if (next) {
      afterNextRender(
        () => {
          this.overflowPanel()?.nativeElement.querySelector<HTMLElement>('a')?.focus();
        },
        { injector: this.injector },
      );
    }
  }

  onEscape(event: Event): void {
    if (!this.menuOpen()) {
      return;
    }
    event.preventDefault();
    this.closeMenu(true);
  }

  onArrow(event: Event, direction: 1 | -1): void {
    if (!this.menuOpen()) {
      return;
    }
    const items = Array.from(
      this.overflowPanel()?.nativeElement.querySelectorAll<HTMLElement>('a') ?? [],
    );
    if (items.length === 0) {
      return;
    }
    event.preventDefault();
    const currentIndex = items.indexOf(document.activeElement as HTMLElement);
    const nextIndex = (currentIndex + direction + items.length) % items.length;
    items[nextIndex]?.focus();
  }

  closeMenu(returnFocus = false): void {
    if (!this.menuOpen()) {
      return;
    }
    this.menuOpen.set(false);
    if (returnFocus) {
      afterNextRender(
        () => {
          this.moreButton()?.nativeElement.focus();
        },
        { injector: this.injector },
      );
    }
  }
}
