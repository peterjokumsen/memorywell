import { ChangeDetectionStrategy, Component, inject } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { ActivatedRoute } from '@angular/router';
import { EmptyStateComponent } from '@memorywell/web-lib-ui';

@Component({
  selector: 'mw-remote-unavailable',
  standalone: true,
  imports: [MatButtonModule, EmptyStateComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <mw-empty-state
      title="Module temporarily unavailable"
      [description]="'Could not load the ' + remoteName + ' micro-frontend. Please try again.'"
    >
      <button mat-flat-button color="primary" (click)="reload()">Reload</button>
    </mw-empty-state>
  `,
})
export class RemoteUnavailableComponent {
  private readonly route = inject(ActivatedRoute);
  readonly remoteName = this.route.snapshot.data['remote'] ?? 'requested';

  reload(): void {
    window.location.reload();
  }
}
