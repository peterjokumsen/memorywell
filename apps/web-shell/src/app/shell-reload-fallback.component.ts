import { ChangeDetectionStrategy, Component, InjectionToken, inject, input } from '@angular/core';

export const PAGE_RELOAD = new InjectionToken<() => void>('mw.page-reload', {
  providedIn: 'root',
  factory: () => () => window.location.reload(),
});

@Component({
  selector: 'mw-shell-reload-fallback',
  standalone: true,
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div
      class="shell-reload-fallback"
      [class.shell-reload-fallback--compact]="compact()"
      role="alert"
    >
      <span class="shell-reload-fallback__title">{{ title() }}</span>
      <span class="shell-reload-fallback__message">{{ message() }}</span>
      <button
        type="button"
        class="mw-button mw-button--outlined shell-reload-fallback__action"
        (click)="reload()"
      >
        Reload page
      </button>
    </div>
  `,
  styles: [
    `
      :host {
        display: block;
      }
      .shell-reload-fallback {
        display: flex;
        flex-direction: column;
        align-items: flex-start;
        gap: 0.5rem;
        max-width: 32rem;
        margin: 0 auto;
        padding: 1rem;
        border: 1px solid var(--mw-error);
        border-radius: var(--mw-radius-md);
        background: var(--mw-error-bg);
        color: var(--mw-text);
      }
      .shell-reload-fallback--compact {
        flex-direction: row;
        flex-wrap: wrap;
        align-items: center;
        max-width: none;
        margin: 0;
        padding: 0.25rem 0.5rem;
        font-size: var(--mw-font-size-sm);
      }
      .shell-reload-fallback__title {
        font-weight: var(--mw-font-weight-semibold);
      }
      .shell-reload-fallback__message {
        color: var(--mw-text-muted);
      }
      .shell-reload-fallback__action {
        min-height: var(--mw-action-height-sm);
      }
    `,
  ],
})
export class ShellReloadFallbackComponent {
  private readonly reloadPage = inject(PAGE_RELOAD);
  readonly title = input.required<string>();
  readonly message = input.required<string>();
  readonly compact = input(false);

  reload(): void {
    this.reloadPage();
  }
}
