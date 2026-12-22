import { ChangeDetectionStrategy, Component, input, output } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { MatCardModule } from '@angular/material/card';
import type { Household } from '@memorywell/ts-lib-domain';
import { EmptyStateComponent, StatusBadgeComponent } from '@memorywell/web-lib-ui';
import { ADMIN_LIST_STYLES } from '../admin-list.styles';

@Component({
  selector: 'mw-households-card',
  standalone: true,
  imports: [MatButtonModule, MatCardModule, StatusBadgeComponent, EmptyStateComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <mat-card appearance="outlined" class="admin-card">
      <mat-card-header>
        <mat-card-title>Households ({{ households().length }})</mat-card-title>
      </mat-card-header>
      <mat-card-content>
        <div class="card-toolbar">
          <button
            mat-flat-button
            color="primary"
            type="button"
            [disabled]="busy()"
            (click)="create.emit()"
          >
            New household
          </button>
        </div>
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
                  <div class="item-title">
                    <strong>{{ household.name }}</strong>
                    @if (household.id === activeHouseholdId()) {
                      <mw-status-badge label="Active" tone="success" />
                    }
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
      </mat-card-content>
    </mat-card>
  `,
  styles: [ADMIN_LIST_STYLES],
})
export class HouseholdsCardComponent {
  readonly households = input.required<Household[]>();
  readonly activeHouseholdId = input<string | null>(null);
  readonly busy = input(false);
  readonly create = output<void>();
  readonly selectHousehold = output<string>();
  readonly edit = output<Household>();
}
