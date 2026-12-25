import { ChangeDetectionStrategy, Component, input, output } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import type { ChildChronicle, Household } from '@memorywell/ts-lib-domain';
import {
  ContributorAvatarComponent,
  EmptyStateComponent,
  StatusBadgeComponent,
} from '@memorywell/web-lib-ui';
import { ADMIN_LIST_STYLES } from '../admin-list.styles';

@Component({
  selector: 'mw-chronicles-card',
  standalone: true,
  imports: [MatButtonModule, ContributorAvatarComponent, StatusBadgeComponent, EmptyStateComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <section class="admin-section" aria-labelledby="chronicles-heading">
      <header class="section-header">
        <div class="section-heading">
          <p class="section-eyebrow">Keepsakes</p>
          <h2 id="chronicles-heading" class="section-title">
            Chronicles ({{ chronicles().length }})
            @if (activeHousehold(); as household) {
              <span class="title-context">for {{ household.name }}</span>
            }
          </h2>
          <p class="section-description">
            Each child's chronicle keeps their memories and milestones together.
          </p>
        </div>
        <button
          mat-flat-button
          color="primary"
          type="button"
          [disabled]="busy() || !activeHousehold()"
          (click)="create.emit()"
        >
          New chronicle
        </button>
      </header>
      @if (!activeHousehold()) {
        <mw-empty-state
          [compact]="true"
          title="Select a household"
          description="Select or create a household to manage chronicles."
        />
      } @else if (chronicles().length === 0) {
        <mw-empty-state
          [compact]="true"
          title="No chronicles yet"
          description="Create a chronicle for this household to begin collecting memories."
        />
      } @else {
        <ul class="admin-list" aria-label="Chronicles">
          @for (chronicle of chronicles(); track chronicle.id) {
            <li class="admin-list-item">
              <div class="item-details">
                <mw-contributor-avatar [name]="chronicle.name" size="sm" />
                <div class="item-copy">
                  <div class="item-title">
                    <strong>{{ chronicle.name }}</strong>
                    @if (chronicle.age) {
                      <mw-status-badge [label]="chronicle.age" tone="neutral" />
                    }
                  </div>
                  <span class="muted">
                    {{ chronicle.memoryCount }}
                    {{ chronicle.memoryCount === 1 ? 'memory' : 'memories' }}
                  </span>
                </div>
              </div>
              <div class="item-actions">
                <button
                  mat-stroked-button
                  type="button"
                  [disabled]="busy()"
                  [attr.aria-label]="'Edit chronicle ' + chronicle.name"
                  (click)="edit.emit(chronicle)"
                >
                  Edit
                </button>
              </div>
            </li>
          }
        </ul>
      }
    </section>
  `,
  styles: [ADMIN_LIST_STYLES],
})
export class ChroniclesCardComponent {
  readonly chronicles = input.required<ChildChronicle[]>();
  readonly activeHousehold = input<Household | null>(null);
  readonly busy = input(false);
  readonly create = output<void>();
  readonly edit = output<ChildChronicle>();
}
