import { ChangeDetectionStrategy, Component, input } from '@angular/core';

@Component({
  selector: 'mw-page-header',
  standalone: true,
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <header class="mw-page-header">
      <div class="mw-page-heading">
        <h1 class="mw-page-title">{{ title() }}</h1>
        @if (subtitle()) {
          <p class="mw-page-subtitle">{{ subtitle() }}</p>
        }
      </div>
      <div class="mw-page-actions">
        <ng-content />
      </div>
    </header>
  `,
  styles: [
    `
      .mw-page-header {
        display: flex;
        flex-wrap: wrap;
        align-items: flex-start;
        justify-content: space-between;
        gap: 1rem;
        margin-bottom: 1.5rem;
        min-width: 0;
      }
      .mw-page-heading {
        flex: 1 1 260px;
        min-width: 0;
      }
      .mw-page-title {
        margin: 0;
        font-size: clamp(1.4rem, 4vw, 1.75rem);
        font-weight: 600;
        line-height: 1.2;
        color: var(--mw-text);
        overflow-wrap: anywhere;
      }
      .mw-page-subtitle {
        margin: 0.25rem 0 0;
        color: var(--mw-text-muted);
        overflow-wrap: anywhere;
      }
      .mw-page-actions {
        display: flex;
        flex: 0 1 auto;
        flex-wrap: wrap;
        align-items: center;
        justify-content: flex-end;
        gap: 0.5rem;
        min-width: 0;
        max-width: 100%;
      }
      .mw-page-actions > * {
        max-width: 100%;
      }
      @media (max-width: 640px) {
        .mw-page-header {
          flex-direction: column;
          gap: 0.75rem;
        }
        .mw-page-heading,
        .mw-page-actions {
          width: 100%;
          flex: 0 0 auto;
        }
        .mw-page-actions {
          justify-content: flex-start;
        }
      }
    `,
  ],
})
export class PageHeaderComponent {
  readonly title = input.required<string>();
  readonly subtitle = input<string>('');
}
