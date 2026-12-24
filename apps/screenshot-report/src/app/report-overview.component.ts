import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';
import type { ScreenshotManifest } from './manifest';
import { displayRunValue, resolveReportOverview, safeRunUrl } from './report-provenance';

@Component({
  selector: 'mw-report-overview',
  standalone: true,
  templateUrl: './report-overview.component.html',
  styleUrl: './report-overview.component.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class ReportOverviewComponent {
  readonly manifest = input<ScreenshotManifest | null>(null);

  readonly overview = computed(() => {
    const current = this.manifest();
    return current ? resolveReportOverview(current) : null;
  });

  readonly displayRunValue = displayRunValue;
  readonly safeRunUrl = safeRunUrl;
}
