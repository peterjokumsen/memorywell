import { ChangeDetectionStrategy, Component, inject } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { RouterLink } from '@angular/router';
import { SessionContextService } from '@memorywell/web-lib-auth';
import { EmptyStateComponent, PageHeaderComponent } from '@memorywell/web-lib-ui';

@Component({
  selector: 'mw-locked-recipient',
  standalone: true,
  imports: [MatButtonModule, RouterLink, PageHeaderComponent, EmptyStateComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <mw-page-header title="Your chronicle is locked" [subtitle]="subtitle()" />

    <mw-empty-state
      title="A keepsake in waiting"
      description="Recipient access unlocks at the chronicle milestone. Please sign in again when it is ready."
    >
      <a mat-stroked-button routerLink="/">Back to MemoryWell</a>
    </mw-empty-state>
  `,
})
export class LockedRecipientComponent {
  private readonly session = inject(SessionContextService);

  subtitle(): string {
    const chronicle = this.session.activeChronicle();
    return chronicle
      ? `${chronicle.name} is reserved for a future milestone.`
      : 'This chronicle is reserved for a future milestone.';
  }
}
