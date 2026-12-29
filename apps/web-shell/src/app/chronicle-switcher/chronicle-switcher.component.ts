import { ChangeDetectionStrategy, Component, input, output } from '@angular/core';
import { MatMenuModule } from '@angular/material/menu';
import type { ChildChronicle } from '@memorywell/ts-lib-domain';

const CHEVRON_ICON = 'M7.41 8.59 12 13.17l4.59-4.58L18 10l-6 6-6-6 1.41-1.41z';

@Component({
  selector: 'mw-chronicle-switcher',
  standalone: true,
  imports: [MatMenuModule],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <button
      type="button"
      class="chronicle-switch"
      [matMenuTriggerFor]="chronicleMenu"
      [attr.aria-label]="'Current chronicle: ' + activeChronicleName() + '. Switch chronicle'"
    >
      <span class="chronicle-name">{{ activeChronicleName() }}</span>
      <svg class="chronicle-chevron" viewBox="0 0 24 24" aria-hidden="true" focusable="false">
        <path [attr.d]="chevronIcon" />
      </svg>
    </button>
    <mat-menu #chronicleMenu="matMenu" xPosition="before" yPosition="below">
      @for (chronicle of chronicles(); track chronicle.id) {
        <button
          mat-menu-item
          type="button"
          [class.is-selected]="chronicle.id === activeChronicleId()"
          [attr.aria-pressed]="chronicle.id === activeChronicleId()"
          (click)="chronicleSelected.emit(chronicle.id)"
        >
          <span>{{ chronicle.name }}</span>
          @if (chronicle.id === activeChronicleId()) {
            <span class="chronicle-menu-check" aria-hidden="true">✓</span>
          }
        </button>
      }
    </mat-menu>
  `,
  styles: [
    `
      :host {
        display: inline-flex;
        min-width: 0;
      }
    `,
  ],
})
export class ChronicleSwitcherComponent {
  readonly chronicles = input.required<readonly ChildChronicle[]>();
  readonly activeChronicleId = input.required<string | null>();
  readonly activeChronicleName = input.required<string>();
  readonly chronicleSelected = output<string>();
  readonly chevronIcon = CHEVRON_ICON;
}
