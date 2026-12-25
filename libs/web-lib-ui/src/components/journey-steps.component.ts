import { ChangeDetectionStrategy, Component, input } from '@angular/core';

export interface JourneyStep {
  title: string;
  description: string;
}

/**
 * Accessible ordered guidance for first-run and ongoing family journeys.
 * Steps are announced as a labelled ordered list and use shared theme tokens.
 */
@Component({
  selector: 'mw-journey-steps',
  standalone: true,
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <ol class="mw-journey-steps" [attr.aria-label]="label()">
      @for (step of steps(); track $index) {
        <li class="mw-journey-step">
          <span class="mw-journey-marker" aria-hidden="true">{{ $index + 1 }}</span>
          <div class="mw-journey-copy">
            <p class="mw-journey-title">{{ step.title }}</p>
            <p class="mw-journey-description">{{ step.description }}</p>
          </div>
        </li>
      }
    </ol>
  `,
  styles: [
    `
      .mw-journey-steps {
        display: grid;
        gap: var(--mw-space-3);
        margin: 0;
        padding: 0;
        list-style: none;
      }
      .mw-journey-step {
        display: flex;
        align-items: flex-start;
        gap: var(--mw-space-3);
        min-width: 0;
        padding: var(--mw-space-3);
        border: 1px solid var(--mw-border);
        border-radius: var(--mw-radius-md);
        background: var(--mw-surface-variant);
      }
      .mw-journey-marker {
        display: inline-flex;
        align-items: center;
        justify-content: center;
        flex: 0 0 auto;
        width: 1.75rem;
        height: 1.75rem;
        border-radius: var(--mw-radius-pill);
        background: var(--mw-primary);
        color: var(--mw-on-primary);
        font-size: var(--mw-font-size-sm);
        font-weight: var(--mw-font-weight-semibold);
      }
      .mw-journey-copy {
        min-width: 0;
      }
      .mw-journey-title {
        margin: 0;
        color: var(--mw-text);
        font-weight: var(--mw-font-weight-semibold);
        overflow-wrap: anywhere;
      }
      .mw-journey-description {
        margin: var(--mw-space-1) 0 0;
        color: var(--mw-text-muted);
        font-size: var(--mw-font-size-sm);
        line-height: var(--mw-line-height-normal);
        overflow-wrap: anywhere;
      }
      @media (max-width: 480px) {
        .mw-journey-step {
          padding: var(--mw-space-2);
        }
      }
    `,
  ],
})
export class JourneyStepsComponent {
  readonly steps = input.required<readonly JourneyStep[]>();
  readonly label = input('Getting started');
}
