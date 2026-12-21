import { ChangeDetectionStrategy, Component, input, output } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { MatCardModule } from '@angular/material/card';
import type { Invite } from '@memorywell/ts-lib-domain';
import { StatusBadgeComponent, type StatusBadgeTone } from '@memorywell/web-lib-ui';
import { ADMIN_LIST_STYLES } from '../admin-list.styles';

@Component({
  selector: 'mw-invitations-card',
  standalone: true,
  imports: [MatButtonModule, MatCardModule, StatusBadgeComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <mat-card appearance="outlined" class="admin-card">
      <mat-card-header>
        <mat-card-title>Invitations ({{ invites().length }})</mat-card-title>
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
            New invitation
          </button>
        </div>
        @if (!hasActiveHousehold()) {
          <p class="muted">Select or create a household to manage invitations.</p>
        } @else if (invites().length === 0) {
          <p class="muted">No invitations yet for this household.</p>
        } @else {
          <ul class="admin-list" aria-label="Invitations">
            @for (invite of invites(); track invite.id) {
              <li class="admin-list-item">
                <div class="item-details">
                  <div class="item-title">
                    <strong>{{ invite.canonicalRelation }}</strong>
                    <mw-status-badge [label]="invite.role" tone="info" />
                    <mw-status-badge [label]="invite.status" [tone]="statusTone(invite.status)" />
                  </div>
                  <span class="muted">
                    @if (invite.displayAlias) {
                      {{ invite.displayAlias }} ·
                    }
                    @if (invite.expiresAt) {
                      Expires {{ invite.expiresAt }}
                    } @else {
                      No expiry set
                    }
                  </span>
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
      </mat-card-content>
    </mat-card>
  `,
  styles: [ADMIN_LIST_STYLES],
})
export class InvitationsCardComponent {
  readonly invites = input.required<Invite[]>();
  readonly hasActiveHousehold = input(false);
  readonly busy = input(false);
  readonly create = output<void>();
  readonly revoke = output<Invite>();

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
