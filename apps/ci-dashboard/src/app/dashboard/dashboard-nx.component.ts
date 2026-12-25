import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';
import {
  formatCount,
  formatDuration,
  formatPercent,
  safeHttpUrl,
  statusClass,
  statusLabel,
} from './dashboard-format';
import type { DashboardNxSummary, DashboardReport } from './dashboard-report';

@Component({
  selector: 'mw-dashboard-nx',
  standalone: true,
  templateUrl: './dashboard-nx.component.html',
  styleUrl: './dashboard-nx.component.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class DashboardNxComponent {
  readonly report = input.required<DashboardReport>();

  readonly nx = computed(() => this.report().nx);
  readonly aggregate = computed(() => this.report().nx.aggregate);
  readonly cloudUrl = computed(() => safeHttpUrl(this.report().nx.cloud.runUrl));
  readonly resourceUrl = computed(() =>
    safeHttpUrl(this.report().links.find((link) => link.label.includes('resource usage'))?.url),
  );

  readonly formatCount = formatCount;
  readonly formatDuration = formatDuration;
  readonly formatPercent = formatPercent;
  readonly statusClass = statusClass;
  readonly statusLabel = statusLabel;

  hasTaskMetrics(): boolean {
    return this.aggregate().tasksAvailable === true;
  }

  cacheRateLabel(summary: DashboardNxSummary): string {
    if (!summary.tasksAvailable) return 'unavailable';
    if (summary.cacheHitRatePercent === null) {
      return `unavailable — no cacheable tasks observed (denominator ${summary.cacheableObserved ?? 0})`;
    }
    return `${formatPercent(summary.cacheHitRatePercent)} of ${formatCount(
      summary.cacheableObserved,
    )} cacheable observed tasks`;
  }

  taskCount(summary: DashboardNxSummary, key: keyof DashboardNxSummary): string {
    if (!summary.tasksAvailable) return 'unavailable';
    const value = summary[key];
    return typeof value === 'number' ? formatCount(value) : 'unavailable';
  }

  creditsLabel(): string {
    const credits = this.nx().credits;
    const parts: string[] = [];
    if (credits.measured !== null) {
      parts.push(`${formatCount(credits.measured)} measured credits`);
    } else {
      parts.push('measured credits unavailable');
    }
    if (credits.estimateCredits !== null) {
      parts.push(
        `${formatCount(credits.estimateCredits)} estimated credits (${credits.estimateKind || 'estimate'}; not a billed amount)`,
      );
    } else {
      parts.push('no credit estimate available');
    }
    return parts.join(' · ');
  }

  workerLabel(): string {
    const workers = this.nx().workers;
    if (workers.requested === null && workers.started === null) {
      return 'No distributed workers requested for this invocation.';
    }
    return `Requested ${formatCount(workers.requested)} · started ${formatCount(
      workers.started,
    )} · stop reason ${workers.stopReason || 'unavailable'}`;
  }
}
