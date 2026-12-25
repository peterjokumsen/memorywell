import { ChangeDetectionStrategy, Component, input, output } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import type { Household } from '@memorywell/ts-lib-domain';
import {
  ContributorAvatarComponent,
  EmptyStateComponent,
  StatusBadgeComponent,
} from '@memorywell/web-lib-ui';
import { ADMIN_LIST_STYLES } from '../admin-list.styles';

@Component({
  selector: 'mw-households-card',
  standalone: true,
  imports: [MatButtonModule, ContributorAvatarComponent, StatusBadgeComponent, EmptyStateComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <section class="admin-section" aria-labelledby="households-heading">
      <header class="section-header">
        <div class="section-heading">
          <p class="section-eyebrow">Family spaces</p>
          <h2 id="households-heading" class="section-title">
            Households ({{ households().length }})
          </h2>
          <p class="section-description">Choose which household you are organizing.</p>
        </div>
      </header>
      @if (households().length === 0) {
        <mw-empty-state
          [compact]="true"
          title="No households yet"
          description="Create a household to start organizing chronicles."
        />
      } @else {
        <ul class="admin-list" aria-label="Households">
          @for (household of households(); track household.id) {
            <li class="admin-list-item">
              <div class="item-details">
                <mw-contributor-avatar [name]="household.name" size="sm" />
                <div class="item-copy">
                  <div class="item-title">
                    <strong>{{ household.name }}</strong>
                    @if (household.id === activeHouseholdId()) {
                      <mw-status-badge label="Active" tone="success" />
                    }
                  </div>
                  <span class="muted">
                    {{
                      household.id === activeHouseholdId()
                        ? 'Currently managing this household'
                        : 'Available household'
                    }}
                  </span>
                </div>
              </div>
              <div class="item-actions">
                @if (household.id !== activeHouseholdId()) {
                  <button
                    mat-button
                    type="button"
                    [disabled]="busy()"
                    [attr.aria-label]="'Make ' + household.name + ' active'"
                    (click)="selectHousehold.emit(household.id)"
                  >
                    Use
                  </button>
                }
                <button
                  mat-stroked-button
                  type="button"
                  [disabled]="busy()"
                  [attr.aria-label]="'Edit household ' + household.name"
                  (click)="edit.emit(household)"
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
export class HouseholdsCardComponent {
  readonly households = input.required<Household[]>();
  readonly activeHouseholdId = input<string | null>(null);
  readonly busy = input(false);
  readonly selectHousehold = output<string>();
  readonly edit = output<Household>();
}
