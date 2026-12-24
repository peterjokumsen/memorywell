import { ChangeDetectionStrategy, Component, input, output } from '@angular/core';
import type { ScreenshotManifestEntry } from './manifest';
import { formatInteger, groupPanelId, statusIcon } from './report-display';
import type { GroupToggleEvent } from './report-gallery.component';
import type { MatrixGroup } from './report-matrix';

@Component({
  selector: 'mw-report-matrix',
  standalone: true,
  templateUrl: './report-matrix.component.html',
  styleUrl: './report-matrix.component.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class ReportMatrixComponent {
  readonly groups = input.required<readonly MatrixGroup[]>();
  readonly collapsedGroups = input.required<ReadonlySet<string>>();

  readonly groupToggle = output<GroupToggleEvent>();
  readonly openEntry = output<ScreenshotManifestEntry>();

  readonly statusIcon = statusIcon;
  readonly format = formatInteger;

  isCollapsed(platform: string, app: string): boolean {
    return this.collapsedGroups().has(`${platform}/${app}`);
  }

  panelId(platform: string, app: string): string {
    return groupPanelId(platform, app);
  }
}
