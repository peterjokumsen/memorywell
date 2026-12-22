import { ChangeDetectionStrategy, Component, input, output } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { MatCardModule } from '@angular/material/card';
import type { ChildChronicle, Household } from '@memorywell/ts-lib-domain';
import { EmptyStateComponent } from '@memorywell/web-lib-ui';
import { ADMIN_LIST_STYLES } from '../admin-list.styles';

@Component({
  selector: 'mw-chronicles-card',
  standalone: true,
  imports: [MatButtonModule, MatCardModule, EmptyStateComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <mat-card appearance="outlined" class="admin-card">
      <mat-card-header>
        <mat-card-title>
          Chronicles
          @if (activeHousehold(); as household) {
            <span class="title-context">for {{ household.name }}</span>
          }
          ({{ chronicles().length }})
        </mat-card-title>
      </mat-card-header>
      <mat-card-content>
        <div class="card-toolbar">
          <button
            mat-flat-button
            color="primary"
            type="button"
            [disabled]="busy() || !activeHousehold()"
            (click)="create.emit()"
          >
            New chronicle
          </button>
        </div>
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
                  <strong>{{ chronicle.name }}</strong>
                  @if (chronicle.age) {
                    <span class="muted">{{ chronicle.age }}</span>
                  }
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
      </mat-card-content>
    </mat-card>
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
