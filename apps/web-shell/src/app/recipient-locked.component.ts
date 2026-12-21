import { ChangeDetectionStrategy, Component } from '@angular/core';
import { MatCardModule } from '@angular/material/card';
import { PageHeaderComponent } from '@memorywell/web-lib-ui';

@Component({
  selector: 'mw-recipient-locked',
  standalone: true,
  imports: [MatCardModule, PageHeaderComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <mw-page-header
      title="This chronicle is locked"
      subtitle="Your family keeps this MemoryWell for you until its unlock milestone."
    />

    <mat-card appearance="outlined" class="locked-card">
      <mat-card-content>
        <p>
          Your account is a Recipient account. Memories stay safely preserved and will be ready when
          the chronicle unlocks.
        </p>
      </mat-card-content>
    </mat-card>
  `,
  styles: [
    `
      .locked-card {
        max-width: 560px;
        border-radius: var(--mw-radius-card);
      }
      .locked-card p {
        margin: 0;
        line-height: 1.6;
      }
    `,
  ],
})
export class RecipientLockedComponent {}
