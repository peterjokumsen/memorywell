import { ChangeDetectionStrategy, Component, inject } from '@angular/core';
import { MatButtonModule } from '@angular/material/button';
import { ActivatedRoute, RouterLink } from '@angular/router';
import { ErrorStateComponent } from '@memorywell/web-lib-ui';

@Component({
  selector: 'mw-remote-unavailable',
  standalone: true,
  imports: [MatButtonModule, RouterLink, ErrorStateComponent],
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <mw-error-state
      title="This page could not load"
      description="We could not open this part of MemoryWell right now. Try reloading, or return to MemoryWell and navigate back to the page."
      [retryable]="true"
      retryLabel="Reload page"
      (retry)="reload()"
    >
      <a mat-stroked-button routerLink="/">Back to MemoryWell</a>
    </mw-error-state>
  `,
})
export class RemoteUnavailableComponent {
  private readonly route = inject(ActivatedRoute);
  private readonly remoteName = this.route.snapshot.data['remote'] ?? 'requested';

  constructor() {
    console.error('[remote-unavailable] Failed to load remote module', {
      remote: this.remoteName,
    });
  }

  reload(): void {
    window.location.reload();
  }
}
