import {
  resolveExpectedCoverage,
  scenarioKey,
  type ExpectedCoverageOutcome,
  type ExpectedCoverageResult,
} from './expected-coverage';
import type {
  ExpectedScenarioTheme,
  ScreenshotManifest,
  ScreenshotManifestEntry,
  ScreenshotPlatform,
  ScreenshotStatus,
} from './manifest';
import { entryTheme, filterEntries, matchesSearch, type ReportFilters } from './report-filters';

export type MatrixOutcome =
  ScreenshotStatus | Exclude<ExpectedCoverageOutcome, 'captured'> | 'not-present';

export interface MatrixCell {
  key: string;
  device: string;
  state: string;
  outcome: MatrixOutcome;
  label: string;
  cssClass: string;
  entry: ScreenshotManifestEntry | null;
}

export interface MatrixRow {
  state: string;
  theme: string;
  cells: MatrixCell[];
}

export interface MatrixGroup {
  platform: ScreenshotPlatform;
  app: string;
  devices: string[];
  rows: MatrixRow[];
}

interface GroupSource {
  platform: ScreenshotPlatform;
  app: string;
  expected: ScreenshotManifest['expected'];
  entries: ScreenshotManifestEntry[];
}

export function isMatrixSuitable(manifest: ScreenshotManifest | null): boolean {
  return Boolean(manifest?.expected && manifest.expected.length > 0);
}

export function matrixOutcomeDisplay(outcome: MatrixOutcome): {
  label: string;
  cssClass: string;
} {
  switch (outcome) {
    case 'changed':
      return { label: 'Changed', cssClass: 'status-changed' };
    case 'new':
      return { label: 'New', cssClass: 'status-new' };
    case 'removed':
      return { label: 'Removed', cssClass: 'status-removed' };
    case 'unchanged':
      return { label: 'Unchanged', cssClass: 'status-unchanged' };
    case 'expected-missing':
      return { label: 'Missing', cssClass: 'matrix-status-missing' };
    case 'failed':
      return { label: 'Failed capture', cssClass: 'matrix-status-failed' };
    case 'not-run':
      return { label: 'Not run', cssClass: 'matrix-status-not-run' };
    case 'not-applicable':
      return { label: 'Not applicable', cssClass: 'matrix-status-not-applicable' };
    case 'unsupported':
      return { label: 'Unsupported', cssClass: 'matrix-status-unsupported' };
    case 'unknown':
      return { label: 'Unknown', cssClass: 'matrix-status-unknown' };
    case 'not-present':
      return { label: 'Not present', cssClass: 'matrix-status-not-present' };
  }
}

/**
 * Builds a platform/application comparison matrix using actual entries plus
 * optional expected coverage metadata. It never manufactures screenshot entries
 * and labels absent cells with the most specific available evidence.
 */
export function buildMatrixGroups(
  manifest: ScreenshotManifest,
  filters: ReportFilters,
): MatrixGroup[] {
  const entries = manifest.entries;
  const expected = manifest.expected ?? [];
  const coverage = new Map<string, ExpectedCoverageResult>();
  for (const result of resolveExpectedCoverage(manifest)) {
    const key = scenarioKey(result.scenario);
    if (!coverage.has(key)) coverage.set(key, result);
  }
  const actualByKey = new Map(entries.map((entry) => [scenarioKey(entry), entry]));
  const groups: GroupSource[] = [];
  const seenGroups = new Set<string>();
  for (const item of [...expected, ...entries]) {
    if (!matchesGroupFilters(item, filters)) continue;
    const groupKey = `${item.platform}/${item.app}`;
    if (seenGroups.has(groupKey)) continue;
    seenGroups.add(groupKey);
    groups.push({
      platform: item.platform,
      app: item.app,
      expected: expected.filter(
        (scenario) => scenario.platform === item.platform && scenario.app === item.app,
      ),
      entries: entries.filter(
        (entry) => entry.platform === item.platform && entry.app === item.app,
      ),
    });
  }
  groups.sort(
    (left, right) =>
      left.platform.localeCompare(right.platform) || left.app.localeCompare(right.app),
  );
  const statusFiltered = filters.statuses.length > 0;
  return groups
    .map((group) => buildMatrixGroup(group, filters, coverage, actualByKey, statusFiltered))
    .filter((group): group is MatrixGroup => group !== null);
}

function matchesGroupFilters(
  item: { platform: ScreenshotPlatform; app: string; device: string; state: string },
  filters: ReportFilters,
): boolean {
  return (
    matchesSearch(item, filters.search) &&
    (filters.platforms.length === 0 || filters.platforms.includes(item.platform)) &&
    (filters.apps.length === 0 || filters.apps.includes(item.app))
  );
}

function buildMatrixGroup(
  group: GroupSource,
  filters: ReportFilters,
  coverage: Map<string, ExpectedCoverageResult>,
  actualByKey: Map<string, ScreenshotManifestEntry>,
  statusFiltered: boolean,
): MatrixGroup | null {
  if (statusFiltered) {
    return buildFilteredMatrixGroup(group, filters);
  }
  const devices = orderedDevices(group.expected, group.entries, filters);
  if (devices.length === 0) return null;
  const states = orderedStates(group.expected, group.entries, filters);
  if (states.length === 0) return null;
  const rows = states.map((state) => {
    const theme = resolveRowTheme(group.expected, group.entries, state);
    return {
      state,
      theme,
      cells: devices.map((device) => buildMatrixCell(group, device, state, coverage, actualByKey)),
    };
  });
  return { platform: group.platform, app: group.app, devices, rows };
}

function buildFilteredMatrixGroup(group: GroupSource, filters: ReportFilters): MatrixGroup | null {
  const entries = filterEntries(group.entries, filters, group.expected);
  if (entries.length === 0) return null;
  const devices = uniqueSorted(entries.map((entry) => entry.device));
  const states = uniqueSorted(entries.map((entry) => entry.state));
  const rows = states.map((state) => ({
    state,
    theme: resolveRowTheme(group.expected ?? [], entries, state),
    cells: devices.map((device) => {
      const entry =
        entries.find((candidate) => candidate.device === device && candidate.state === state) ??
        null;
      return matrixCell(
        group.platform,
        group.app,
        device,
        state,
        entry?.status ?? 'not-present',
        entry,
      );
    }),
  }));
  return { platform: group.platform, app: group.app, devices, rows };
}

function orderedDevices(
  expected: ScreenshotManifest['expected'],
  entries: ScreenshotManifestEntry[],
  filters: ReportFilters,
): string[] {
  const devices: string[] = [];
  const add = (device: string): void => {
    if (!devices.includes(device)) devices.push(device);
  };
  for (const scenario of expected ?? []) add(scenario.device);
  for (const device of uniqueSorted(entries.map((entry) => entry.device))) add(device);
  const selected = devices.filter((device) => {
    if (filters.devices.length > 0 && !filters.devices.includes(device)) return false;
    return deviceMatchesSearch(device, expected, entries, filters.search);
  });
  return selected;
}

function deviceMatchesSearch(
  device: string,
  expected: ScreenshotManifest['expected'],
  entries: ScreenshotManifestEntry[],
  search: string,
): boolean {
  if (!search.trim()) return true;
  return (
    (expected ?? []).some(
      (scenario) => scenario.device === device && matchesSearch(scenario, search),
    ) || entries.some((entry) => entry.device === device && matchesSearch(entry, search))
  );
}

function orderedStates(
  expected: ScreenshotManifest['expected'],
  entries: ScreenshotManifestEntry[],
  filters: ReportFilters,
): string[] {
  const states: string[] = [];
  const add = (state: string): void => {
    if (!states.includes(state)) states.push(state);
  };
  for (const scenario of expected ?? []) add(scenario.state);
  for (const state of uniqueSorted(entries.map((entry) => entry.state))) add(state);
  return states.filter((state) => {
    if (filters.states.length > 0 && !filters.states.includes(state)) return false;
    if (filters.themes.length > 0) {
      const theme = resolveRowTheme(expected ?? [], entries, state);
      const matchesTheme =
        theme === 'both' ||
        theme === 'any' ||
        (filters.themes as readonly string[]).includes(theme);
      if (!matchesTheme) return false;
    }
    return stateMatchesSearch(state, expected, entries, filters.search);
  });
}

function stateMatchesSearch(
  state: string,
  expected: ScreenshotManifest['expected'],
  entries: ScreenshotManifestEntry[],
  search: string,
): boolean {
  if (!search.trim()) return true;
  return (
    (expected ?? []).some(
      (scenario) => scenario.state === state && matchesSearch(scenario, search),
    ) || entries.some((entry) => entry.state === state && matchesSearch(entry, search))
  );
}

function resolveRowTheme(
  expected: ScreenshotManifest['expected'],
  entries: ScreenshotManifestEntry[],
  state: string,
): string {
  const scenario = (expected ?? []).find((candidate) => candidate.state === state);
  if (scenario) return themeForScenario(scenario.theme, state);
  const entry = entries.find((candidate) => candidate.state === state);
  if (entry) return entryTheme(entry);
  return state.toLowerCase().endsWith('-dark') ? 'dark' : 'light';
}

function themeForScenario(theme: ExpectedScenarioTheme | undefined, state: string): string {
  if (theme === 'light' || theme === 'dark' || theme === 'both' || theme === 'any') {
    return theme;
  }
  return state.toLowerCase().endsWith('-dark') ? 'dark' : 'light';
}

function buildMatrixCell(
  group: GroupSource,
  device: string,
  state: string,
  coverage: Map<string, ExpectedCoverageResult>,
  actualByKey: Map<string, ScreenshotManifestEntry>,
): MatrixCell {
  const key = `${group.platform}/${group.app}/${device}/${state}`;
  const actual = actualByKey.get(key) ?? null;
  if (actual) {
    return matrixCell(group.platform, group.app, device, state, actual.status, actual);
  }
  const expectedResult = coverage.get(key);
  if (expectedResult) {
    const outcome = expectedResult.outcome === 'captured' ? 'unknown' : expectedResult.outcome;
    return matrixCell(group.platform, group.app, device, state, outcome, null);
  }
  return matrixCell(group.platform, group.app, device, state, 'not-present', null);
}

function matrixCell(
  platform: ScreenshotPlatform,
  app: string,
  device: string,
  state: string,
  outcome: MatrixOutcome,
  entry: ScreenshotManifestEntry | null,
): MatrixCell {
  const display = matrixOutcomeDisplay(outcome);
  return {
    key: `${platform}/${app}/${device}/${state}`,
    device,
    state,
    outcome,
    label: display.label,
    cssClass: display.cssClass,
    entry,
  };
}

function uniqueSorted(values: string[]): string[] {
  return [...new Set(values)].sort((left, right) => left.localeCompare(right));
}
