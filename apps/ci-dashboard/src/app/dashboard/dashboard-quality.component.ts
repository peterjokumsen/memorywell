import { ChangeDetectionStrategy, Component, computed, input, output } from '@angular/core';
import {
  formatCount,
  formatPercent,
  safeHttpUrl,
  shortSha,
  statusClass,
  statusLabel,
} from './dashboard-format';
import type { DashboardReport, DashboardRunProvenance } from './dashboard-report';

@Component({
  selector: 'mw-dashboard-quality',
  standalone: true,
  templateUrl: './dashboard-quality.component.html',
  styleUrl: './dashboard-quality.component.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class DashboardQualityComponent {
  readonly report = input.required<DashboardReport>();
  readonly openScreenshots = output<void>();

  readonly costs = computed(() => this.report().coverage);
  readonly sonarUrl = computed(() => safeHttpUrl(this.report().sonar.dashboardUrl));
  readonly qualityLinks = computed(() =>
    this.report()
      .links.filter((link) => ['report', 'artifact', 'pages', 'check', 'docs'].includes(link.kind))
      .map((link) => ({ ...link, safeUrl: safeHttpUrl(link.url) }))
      .filter((link): link is typeof link & { safeUrl: string } => link.safeUrl !== null),
  );

  readonly formatCount = formatCount;
  readonly formatPercent = formatPercent;
  readonly safeUrl = safeHttpUrl;
  readonly shortSha = shortSha;
  readonly statusClass = statusClass;
  readonly statusLabel = statusLabel;

  visualCountsComparable(): boolean {
    const visual = this.report().visual;
    return (
      visual.baseline.status === 'valid' &&
      visual.comparison.status === 'compared' &&
      visual.comparison.complete === true &&
      visual.comparison.comparable === true &&
      visual.comparison.counts !== null
    );
  }

  provenanceRun(run: DashboardRunProvenance | null): string {
    if (!run) return 'unavailable';
    const parts: string[] = [];
    if (run.runId !== null) parts.push(`run #${run.runId}`);
    if (run.commit) parts.push(`commit ${shortSha(run.commit)}`);
    if (run.branch) parts.push(`branch ${run.branch}`);
    if (run.pullRequest !== null) parts.push(`PR #${run.pullRequest}`);
    return parts.length > 0 ? parts.join(' · ') : 'unavailable';
  }
}
