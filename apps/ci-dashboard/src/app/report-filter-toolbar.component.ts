import { ChangeDetectionStrategy, Component, computed, input, output } from '@angular/core';
import { SCREENSHOT_STATUSES } from './manifest';
import { formatInteger, statusIcon } from './report-display';
import type { ReportFilterMenuOption } from './report-filter-menu.component';
import { ReportFilterMenuComponent as FilterMenuComponent } from './report-filter-menu.component';
import {
  ALL_FILTER,
  type ActiveFilterChip,
  type AppCount,
  type FilterField,
  type FilterOptions,
  type ReportFilters,
} from './report-filters';
import { REPORT_SORT_OPTIONS, sortOptionLabel, type ReportSortKey } from './report-metrics';
import { REPORT_VIEWS, type ReportView } from './report-url';

interface FilterMenuConfig {
  field: FilterField;
  testId: string;
  label: string;
  legend: string;
  selectionLabel: string;
  options: ReportFilterMenuOption[];
  selected: readonly string[];
  emptyMessage: string;
  wide: boolean;
}

@Component({
  selector: 'mw-report-filter-toolbar',
  standalone: true,
  imports: [FilterMenuComponent],
  templateUrl: './report-filter-toolbar.component.html',
  styleUrl: './report-filter-toolbar.component.scss',
  changeDetection: ChangeDetectionStrategy.OnPush,
})
export class ReportFilterToolbarComponent {
  readonly entriesCount = input.required<number>();
  readonly displayedCount = input.required<number>();
  readonly options = input.required<FilterOptions>();
  readonly filters = input.required<ReportFilters>();
  readonly appCounts = input.required<readonly AppCount[]>();
  readonly activeChips = input.required<readonly ActiveFilterChip[]>();
  readonly hasActiveFilters = input.required<boolean>();
  readonly sortKey = input.required<ReportSortKey>();
  readonly reportView = input.required<ReportView>();
  readonly runContextLabel = input.required<string>();
  readonly copyStatus = input<string | null>(null);
  readonly copyFallbackUrl = input<string | null>(null);
  readonly viewerOpen = input(false);

  readonly viewChange = output<string>();
  readonly sortChange = output<string>();
  readonly searchChange = output<string>();
  readonly filterToggle = output<{ field: FilterField; value: string }>();
  readonly chipRemove = output<ActiveFilterChip>();
  readonly resetFilters = output<void>();
  readonly copyViewLink = output<void>();

  readonly sortOptions = REPORT_SORT_OPTIONS;
  readonly reportViews = REPORT_VIEWS;
  readonly allFilter = ALL_FILTER;
  readonly format = formatInteger;

  readonly menus = computed<FilterMenuConfig[]>(() => {
    const options = this.options();
    const filters = this.filters();
    const appCounts = new Map<string, number>();
    for (const item of this.appCounts()) {
      appCounts.set(item.app, (appCounts.get(item.app) ?? 0) + item.count);
    }
    return [
      {
        field: 'platform',
        testId: 'filter-platform',
        label: 'Platform',
        legend: 'Platform',
        selectionLabel: this.selectionLabel(filters.platforms),
        options: options.platforms.map((value) => ({ value, label: value })),
        selected: filters.platforms,
        emptyMessage: 'No platforms available',
        wide: false,
      },
      {
        field: 'app',
        testId: 'filter-app',
        label: 'App',
        legend: 'App',
        selectionLabel: this.selectionLabel(filters.apps),
        options: options.apps.map((value) => ({
          value,
          label: value,
          count: formatInteger(appCounts.get(value) ?? 0),
        })),
        selected: filters.apps,
        emptyMessage: 'No apps available',
        wide: false,
      },
      {
        field: 'device',
        testId: 'filter-device',
        label: 'Device',
        legend: 'Device',
        selectionLabel: this.selectionLabel(filters.devices),
        options: options.devices.map((value) => ({ value, label: value })),
        selected: filters.devices,
        emptyMessage: 'No devices available',
        wide: false,
      },
      {
        field: 'state',
        testId: 'filter-state',
        label: 'State',
        legend: 'State',
        selectionLabel: this.selectionLabel(filters.states),
        options: options.states.map((value) => ({ value, label: value })),
        selected: filters.states,
        emptyMessage: 'No states available',
        wide: true,
      },
      {
        field: 'theme',
        testId: 'filter-theme',
        label: 'Screenshot theme',
        legend: 'Screenshot content theme',
        selectionLabel: this.selectionLabel(filters.themes),
        options: options.themes.map((value) => ({ value, label: value })),
        selected: filters.themes,
        emptyMessage: '',
        wide: false,
      },
      {
        field: 'status',
        testId: 'filter-status',
        label: 'Status',
        legend: 'Status',
        selectionLabel: this.selectionLabel(filters.statuses),
        options: SCREENSHOT_STATUSES.map((status) => ({
          value: status,
          label: status,
          icon: statusIcon(status),
        })),
        selected: filters.statuses,
        emptyMessage: '',
        wide: false,
      },
    ];
  });

  selectionLabel(values: readonly string[]): string {
    if (values.length === 0) return 'All';
    if (values.length === 1) return values[0];
    return `${values.length} selected`;
  }

  viewLabel(view: ReportView): string {
    switch (view) {
      case 'matrix':
        return 'Matrix';
      case 'gallery':
        return 'Gallery';
      case 'changes':
        return 'Changes';
    }
  }

  sortLabel(sortKey: ReportSortKey): string {
    return sortOptionLabel(sortKey);
  }

  isAppSelected(app: string): boolean {
    return this.filters().apps.includes(app);
  }
}
