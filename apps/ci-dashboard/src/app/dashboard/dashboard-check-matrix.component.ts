import { ChangeDetectionStrategy, Component, computed, input } from '@angular/core';
import { formatDuration, safeHttpUrl, statusClass, statusLabel } from './dashboard-format';
import type { DashboardCheck, DashboardGateResult, DashboardReport } from './dashboard-report';

const JOB_NAME_HINTS: Record<string, string[]> = {
  preflight: ['Validate Nx affected dependencies', 'preflight'],
  validate: ['Validate workspace', 'Validate Nx workspace', 'validate'],
  'web-e2e': ['E2E (web)', 'web-e2e'],
  'bff-e2e': ['E2E (BFF)', 'bff-e2e'],
  sonar: ['SonarCloud analysis', 'sonar'],
  required: ['Required', 'required'],
};

@Component({
  selector: 'mw-dashboard-check-matrix',
  standalone: true,
  templateUrl: './dashboard-check-matrix.component.html',
  styleUrl: './dashboard-check-matrix.component.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class DashboardCheckMatrixComponent {
  readonly report = input.required<DashboardReport>();

  readonly gateResults = computed(() => this.report().gate.results);
  readonly checks = computed(() => {
    const items = [...this.report().checks];
    return items.sort((left, right) => {
      const rank = (item: DashboardCheck): number => {
        if (item.status === 'success' || item.status === 'not-applicable') return 2;
        return item.required ? 0 : 1;
      };
      return rank(left) - rank(right) || left.label.localeCompare(right.label);
    });
  });

  readonly formatDuration = formatDuration;
  readonly statusLabel = statusLabel;
  readonly statusClass = statusClass;

  jobUrl(job: string): string | null {
    const hints = JOB_NAME_HINTS[job] ?? [job];
    const match = this.report().links.find(
      (link) =>
        link.kind === 'job' &&
        hints.some((hint) => link.label.toLowerCase().includes(hint.toLowerCase())),
    );
    return safeHttpUrl(match?.url);
  }

  requirementLabel(result: DashboardGateResult): string {
    return result.required ? 'required' : 'informational';
  }
}
