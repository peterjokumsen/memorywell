import { ChangeDetectionStrategy, Component, computed, input, signal } from '@angular/core';
import { formatCount } from './dashboard-format';
import type { DashboardReport, DashboardScopeSide } from './dashboard-report';

export type ScopeSelection = 'both' | 'incremental' | 'cumulative';

export interface ScopeView {
  id: 'incremental' | 'cumulative';
  label: string;
  side: DashboardScopeSide;
  projects: string[];
  totalProjects: number;
}

@Component({
  selector: 'mw-dashboard-affected',
  standalone: true,
  templateUrl: './dashboard-affected.component.html',
  styleUrl: './dashboard-affected.component.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class DashboardAffectedComponent {
  readonly report = input.required<DashboardReport>();

  readonly search = signal('');
  readonly target = signal('');
  readonly scopeSelection = signal<ScopeSelection>('both');
  readonly showBothIdentical = signal(false);

  readonly formatCount = formatCount;

  readonly allTargets = computed(() => {
    const sets = new Set<string>();
    for (const side of [this.report().scope.incremental, this.report().scope.cumulative]) {
      for (const target of side.targets) sets.add(target);
    }
    return [...sets].sort((left, right) => left.localeCompare(right));
  });

  readonly identicalScopes = computed(() => {
    const incremental = this.report().scope.incremental;
    const cumulative = this.report().scope.cumulative;
    if (!incremental.affectedProjectsKnown || !cumulative.affectedProjectsKnown) {
      return false;
    }
    if (
      incremental.affectedProjectsTruncated ||
      cumulative.affectedProjectsTruncated ||
      incremental.affectedProjects.length !== cumulative.affectedProjects.length
    ) {
      return false;
    }
    const left = [...incremental.affectedProjects].sort((a, b) => a.localeCompare(b));
    const right = [...cumulative.affectedProjects].sort((a, b) => a.localeCompare(b));
    return left.every((project, index) => project === right[index]);
  });

  readonly scopeViews = computed<ScopeView[]>(() => {
    const report = this.report();
    const selection = this.scopeSelection();
    const target = this.target();
    const identicalCollapsed = this.identicalScopes() && !this.showBothIdentical();
    if (selection === 'incremental') {
      return [this.buildView('incremental', 'Incremental scope', report.scope.incremental, target)];
    }
    if (selection === 'cumulative') {
      return [this.buildView('cumulative', 'Cumulative scope', report.scope.cumulative, target)];
    }
    if (identicalCollapsed) {
      return [
        this.buildView(
          'incremental',
          'Incremental and cumulative (identical sets)',
          report.scope.incremental,
          target,
        ),
      ];
    }
    return [
      this.buildView('incremental', 'Incremental scope', report.scope.incremental, target),
      this.buildView('cumulative', 'Cumulative scope', report.scope.cumulative, target),
    ];
  });

  private buildView(
    id: 'incremental' | 'cumulative',
    label: string,
    side: DashboardScopeSide,
    target: string,
  ): ScopeView {
    const terms = this.search().trim().toLowerCase().split(/\s+/).filter(Boolean);
    const projects = side.affectedProjects.filter((project) =>
      terms.every((term) => project.toLowerCase().includes(term)),
    );
    const totalProjects = side.affectedProjectCount ?? side.affectedProjects.length;
    return {
      id,
      label,
      side,
      projects: target && !side.targets.includes(target) ? [] : projects,
      totalProjects,
    };
  }

  updateSearch(value: string): void {
    this.search.set(value);
  }

  updateTarget(value: string): void {
    this.target.set(value);
  }

  updateScope(value: string): void {
    if (value === 'both' || value === 'incremental' || value === 'cumulative') {
      this.scopeSelection.set(value);
    }
  }

  toggleIdenticalScopes(): void {
    this.showBothIdentical.update((value) => !value);
  }

  targetExcluded(side: DashboardScopeSide): boolean {
    const target = this.target();
    return target.length > 0 && !side.targets.includes(target);
  }

  countLabel(view: ScopeView): string {
    const side = view.side;
    if (!side.affectedProjectsKnown) {
      return 'Affected project list unknown or partial';
    }
    if (this.targetExcluded(side)) {
      return `Target ${this.target()} is not in this scope's planned targets`;
    }
    if (side.affectedProjects.length === 0) {
      return side.affectedProjectCount === 0 || side.status === 'empty'
        ? 'Verified empty affected scope (0 projects)'
        : 'No affected project names were recorded';
    }
    const shown = view.projects.length;
    if (shown !== view.totalProjects) {
      return `Showing ${this.formatCount(shown)} of ${this.formatCount(view.totalProjects)} affected projects`;
    }
    return `${this.formatCount(view.totalProjects)} affected project${view.totalProjects === 1 ? '' : 's'}`;
  }

  hasListMismatch(side: DashboardScopeSide): boolean {
    if (!side.affectedProjectsKnown) return false;
    const declared = side.affectedProjectCount;
    return (
      declared !== null &&
      declared !== side.affectedProjects.length &&
      !side.affectedProjectsTruncated
    );
  }
}
