import { ChangeDetectionStrategy, Component, input, output } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import {
  cadenceForChronicle,
  displayAliasLabel,
  formatCadenceLabel,
  type Contributor,
} from '@memorywell/ts-lib-domain';
import {
  ContributorAvatarComponent,
  EmptyStateComponent,
  StatusBadgeComponent,
} from '@memorywell/web-lib-ui';
import { ADMIN_LIST_STYLES } from '../admin-list.styles';

@Component({
  selector: 'mw-contributors-card',
  standalone: true,
  imports: [MatButtonModule, ContributorAvatarComponent, StatusBadgeComponent, EmptyStateComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <section class="admin-section" aria-labelledby="contributors-heading">
      <header class="section-header">
        <div class="section-heading">
          <p class="section-eyebrow">Circle of Care</p>
          <h2 id="contributors-heading" class="section-title">
            Contributors ({{ contributors().length }})
          </h2>
          <p class="section-description">
            Manage roles, per-chronicle aliases and prompt cadence for relatives.
          </p>
        </div>
        <button
          mat-flat-button
          color="primary"
          type="button"
          [disabled]="busy() || !hasActiveHousehold()"
          (click)="create.emit()"
        >
          Add contributor
        </button>
      </header>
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
                <mw-contributor-avatar [name]="contributor.name" size="sm" />
                <div class="item-copy">
                  <div class="item-title">
                    <strong>{{ aliasLabel(contributor) }}</strong>
                    <mw-status-badge [label]="contributor.role" tone="info" />
                  </div>
                  <span class="muted">
                    {{ contributor.name }} · {{ contributor.canonicalRelation }} ·
                    {{ formatCadence(contributor) }}
                  </span>
                </div>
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
    </section>
  `,
  styles: [ADMIN_LIST_STYLES],
})
export class ContributorsCardComponent {
  readonly contributors = input.required<Contributor[]>();
  readonly activeChronicleId = input<string | null>(null);
  readonly hasActiveHousehold = input(false);
  readonly busy = input(false);
  readonly formatCadence = (contributor: Contributor): string =>
    formatCadenceLabel(cadenceForChronicle(contributor, this.activeChronicleId()));
  readonly create = output<void>();
  readonly edit = output<Contributor>();

  aliasLabel(contributor: Contributor): string {
    return displayAliasLabel(contributor.displayAlias, this.activeChronicleId());
  }
}
