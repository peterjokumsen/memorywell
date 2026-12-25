import { ChangeDetectionStrategy, Component, input, output } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import type { Invite } from '@memorywell/ts-lib-domain';
import {
  EmptyStateComponent,
  StatusBadgeComponent,
  formatReadableDate,
  type StatusBadgeTone,
} from '@memorywell/web-lib-ui';
import { ADMIN_LIST_STYLES } from '../admin-list.styles';

function inviteStatusLabel(status: Invite['status']): string {
  switch (status) {
    case 'claimed':
      return 'Claimed';
    case 'revoked':
      return 'Revoked';
    default:
      return 'Pending';
  }
}

@Component({
  selector: 'mw-invitations-card',
  standalone: true,
  imports: [MatButtonModule, StatusBadgeComponent, EmptyStateComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <section class="admin-section" aria-labelledby="invitations-heading">
      <header class="section-header">
        <div class="section-heading">
          <p class="section-eyebrow">Welcoming relatives</p>
          <h2 id="invitations-heading" class="section-title">
            Invitations ({{ invites().length }})
          </h2>
          <p class="section-description">
            Share one-time invitations so relatives can claim access to this household.
          </p>
        </div>
        <button
          mat-flat-button
          color="primary"
          type="button"
          [disabled]="busy() || !hasActiveHousehold()"
          (click)="create.emit()"
        >
          New invitation
        </button>
      </header>
      @if (!hasActiveHousehold()) {
        <mw-empty-state
          [compact]="true"
          title="Select a household"
          description="Select or create a household to manage invitations."
        />
      } @else if (invites().length === 0) {
        <mw-empty-state
          [compact]="true"
          title="No invitations yet"
          description="Create an invitation to welcome a contributor to this household."
        />
      } @else {
        <ul class="admin-list" aria-label="Invitations">
          @for (invite of invites(); track invite.id) {
            <li class="admin-list-item">
              <div class="item-details">
                <div class="item-copy">
                  <div class="item-title">
                    <strong>{{ invite.canonicalRelation }}</strong>
                    <mw-status-badge [label]="invite.role" tone="info" />
                    <mw-status-badge
                      [label]="statusLabel(invite.status)"
                      [tone]="statusTone(invite.status)"
                    />
                  </div>
                  <span class="muted">
                    @if (invite.displayAlias) {
                      {{ invite.displayAlias }} ·
                    }
                    @if (invite.expiresAt) {
                      Expires {{ formatDate(invite.expiresAt) }}
                    } @else {
                      No expiry set
                    }
                  </span>
                </div>
              </div>
              <div class="item-actions">
                @if (invite.status === 'pending') {
                  <button
                    mat-stroked-button
                    color="warn"
                    type="button"
                    [disabled]="busy()"
                    [attr.aria-label]="'Revoke invitation for ' + invite.canonicalRelation"
                    (click)="revoke.emit(invite)"
                  >
                    Revoke
                  </button>
                }
              </div>
            </li>
          }
        </ul>
      }
    </section>
  `,
  styles: [ADMIN_LIST_STYLES],
})
export class InvitationsCardComponent {
  readonly invites = input.required<Invite[]>();
  readonly hasActiveHousehold = input(false);
  readonly busy = input(false);
  readonly create = output<void>();
  readonly revoke = output<Invite>();

  statusLabel(status: Invite['status']): string {
    return inviteStatusLabel(status);
  }

  formatDate(value: string): string {
    return formatReadableDate(value);
  }

  statusTone(status: Invite['status']): StatusBadgeTone {
    switch (status) {
      case 'claimed':
        return 'success';
      case 'revoked':
        return 'error';
      default:
        return 'warning';
    }
  }
}
