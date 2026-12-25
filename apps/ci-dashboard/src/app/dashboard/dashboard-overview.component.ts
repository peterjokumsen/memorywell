import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';
import { DashboardCheckMatrixComponent } from './dashboard-check-matrix.component';
import {
  formatDuration,
  isFailureStatus,
  safeHttpUrl,
  shortSha,
  statusClass,
  statusLabel,
} from './dashboard-format';
import type { DashboardCheck, DashboardReport } from './dashboard-report';

@Component({
  selector: 'mw-dashboard-overview',
  standalone: true,
  imports: [DashboardCheckMatrixComponent],
  templateUrl: './dashboard-overview.component.html',
  styleUrl: './dashboard-overview.component.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class DashboardOverviewComponent {
  readonly report = input.required<DashboardReport>();

  readonly failedChecks = computed<DashboardCheck[]>(() =>
    this.report().checks.filter((check) => check.required && isFailureStatus(check.status)),
  );
  readonly errorDiagnostics = computed(() =>
    this.report().diagnostics.filter((item) => item.severity === 'error'),
  );
  readonly warningDiagnostics = computed(() =>
    this.report().diagnostics.filter((item) => item.severity === 'warning'),
  );
  readonly overallFailed = computed(() => {
    const report = this.report();
    return (
      report.gate.status === 'failure' ||
      report.status === 'failure' ||
      report.gate.status === 'cancelled' ||
      report.status === 'cancelled'
    );
  });
  readonly runLinks = computed(() =>
    this.report()
      .links.map((link) => ({ ...link, safeUrl: safeHttpUrl(link.url) }))
      .filter((link): link is typeof link & { safeUrl: string } => link.safeUrl !== null),
  );

  readonly formatDuration = formatDuration;
  readonly safeUrl = safeHttpUrl;
  readonly shortSha = shortSha;
  readonly statusLabel = statusLabel;
  readonly statusClass = statusClass;

  prUrl(): string | null {
    const report = this.report();
    if (!report.candidate.pullRequest) return null;
    if (!/^[A-Za-z0-9_.-]+\/[A-Za-z0-9_.-]+$/.test(report.repository)) return null;
    return `https://github.com/${report.repository}/pull/${report.candidate.pullRequest}`;
  }

  noAffectedLabel(): string {
    const value = this.report().noAffected;
    if (value === true) return 'Yes — verified no affected tasks';
    if (value === false) return 'No';
    return 'Unknown — task metadata unavailable or incomplete';
  }

  elapsedLabel(): string {
    const elapsed = this.report().run.elapsedSeconds ?? this.report().timings.elapsedSeconds;
    if (elapsed !== null) return `${formatDuration(elapsed)} (measured through report generation)`;
    if (this.report().timings.reason) return `unavailable — ${this.report().timings.reason}`;
    return 'unavailable';
  }

  scopeSummary(): string {
    const scope = this.report().scope;
    return `${scope.mode} (${scope.reason}) · validation ${scope.validationMode} (${scope.validationReason})`;
  }

  stackContext(): string {
    const baseRef = this.report().candidate.baseRef;
    if (!baseRef) return 'Base ref unavailable';
    if (baseRef === 'main') return 'Targets main';
    return `Stacked / non-main target: ${baseRef}`;
  }
}
