import { ChangeDetectionStrategy, Component, input } from '@angular/core';

@Component({
  selector: 'mw-page-header',
  standalone: true,
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <header class="mw-page-header">
      <div>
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
        align-items: flex-start;
        justify-content: space-between;
        gap: 1rem;
        margin-bottom: 1.5rem;
      }
      .mw-page-title {
        margin: 0;
        font-size: 1.75rem;
        font-weight: 600;
        color: var(--mw-text);
      }
      .mw-page-subtitle {
        margin: 0.25rem 0 0;
        color: var(--mw-text-muted);
      }
      .mw-page-actions {
        display: flex;
        align-items: center;
        gap: 0.5rem;
      }
    `,
  ],
})
export class PageHeaderComponent {
  readonly title = input.required<string>();
  readonly subtitle = input<string>('');
}
