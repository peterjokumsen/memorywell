import { ChangeDetectionStrategy, Component, input, output } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { MatCardModule } from '@angular/material/card';
import { displayAliasLabel, formatCadenceLabel, type Contributor } from '@memorywell/ts-lib-domain';
import {
  ContributorAvatarComponent,
  EmptyStateComponent,
  StatusBadgeComponent,
} from '@memorywell/web-lib-ui';
import { ADMIN_LIST_STYLES } from '../admin-list.styles';

@Component({
  selector: 'mw-contributors-card',
  standalone: true,
  imports: [
    MatButtonModule,
    MatCardModule,
    ContributorAvatarComponent,
    StatusBadgeComponent,
    EmptyStateComponent,
  ],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <mat-card appearance="outlined" class="admin-card">
      <mat-card-header>
        <mat-card-title>Contributors ({{ contributors().length }})</mat-card-title>
      </mat-card-header>
      <mat-card-content>
        <div class="card-toolbar">
          <button
            mat-flat-button
            color="primary"
            type="button"
            [disabled]="busy() || !hasActiveHousehold()"
            (click)="create.emit()"
          >
            Add contributor
          </button>
        </div>
        @if (!hasActiveHousehold()) {
          <mw-empty-state
            [compact]="true"
            title="Select a household"
            description="Select or create a household to manage contributors."
          />
        } @else if (contributors().length === 0) {
          <mw-empty-state
            [compact]="true"
            title="No contributors yet"
            description="Add a contributor to this household to start sharing memories."
          />
        } @else {
          <ul class="admin-list" aria-label="Contributors">
            @for (contributor of contributors(); track contributor.id) {
              <li class="admin-list-item">
                <div class="item-details">
                  <div class="item-title">
                    <mw-contributor-avatar [name]="contributor.name" size="sm" />
                    <strong>{{ aliasLabel(contributor) }}</strong>
                    <mw-status-badge [label]="contributor.role" tone="info" />
                  </div>
                  <span class="muted">
                    {{ contributor.name }} · {{ contributor.canonicalRelation }} ·
                    {{ formatCadence(contributor.cadence) }}
                  </span>
                </div>
                <div class="item-actions">
                  <button
                    mat-stroked-button
                    type="button"
                    [disabled]="busy()"
                    [attr.aria-label]="'Edit contributor ' + aliasLabel(contributor)"
                    (click)="edit.emit(contributor)"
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
export class ContributorsCardComponent {
  readonly contributors = input.required<Contributor[]>();
  readonly activeChronicleId = input<string | null>(null);
  readonly hasActiveHousehold = input(false);
  readonly busy = input(false);
  readonly formatCadence = formatCadenceLabel;
  readonly create = output<void>();
  readonly edit = output<Contributor>();

  aliasLabel(contributor: Contributor): string {
    return displayAliasLabel(contributor.displayAlias, this.activeChronicleId());
  }
}
