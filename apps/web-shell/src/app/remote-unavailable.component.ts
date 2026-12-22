import { ChangeDetectionStrategy, Component, inject } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { ActivatedRoute } from '@angular/router';
import { ErrorStateComponent } from '@memorywell/web-lib-ui';

@Component({
  selector: 'mw-remote-unavailable',
  standalone: true,
  imports: [MatButtonModule, ErrorStateComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <mw-error-state
      title="Module temporarily unavailable"
      [description]="'Could not load the ' + remoteName + ' micro-frontend. Please try again.'"
      [retryable]="true"
      retryLabel="Reload"
      (retry)="reload()"
    />
  `,
})
export class RemoteUnavailableComponent {
  private readonly route = inject(ActivatedRoute);
  readonly remoteName = this.route.snapshot.data['remote'] ?? 'requested';

  reload(): void {
    window.location.reload();
  }
}
