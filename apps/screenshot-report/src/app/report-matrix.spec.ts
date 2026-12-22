import { describe, expect, it } from 'vitest';
import type {
  ExpectedScreenshotScenario,
  ScreenshotManifest,
  ScreenshotManifestEntry,
} from './manifest';
import { ALL_FILTER, defaultFilters, type ReportFilters } from './report-filters';
import { buildMatrixGroups, isMatrixSuitable, matrixOutcomeDisplay } from './report-matrix';

function entry(
  state: string,
  status: ScreenshotManifestEntry['status'],
  overrides: Partial<ScreenshotManifestEntry> = {},
): ScreenshotManifestEntry {
  const base: ScreenshotManifestEntry = {
    platform: 'mobile',
    app: 'app-one',
    device: 'desk',
    state,
    status,
    images: {
      current: `images/current/app-one/desk/${state}.png`,
    },
  };
  if (status === 'changed') {
    base.images = {
      current: `images/current/app-one/desk/${state}.png`,
      previous: `images/previous/app-one/desk/${state}.png`,
      diff: `images/diff/app-one/desk/${state}.png`,
    };
    base.diffPixels = 1;
    base.comparisonPixels = 100;
  }
  if (status === 'removed') {
    base.images = { previous: `images/previous/app-one/desk/${state}.png` };
  }
  return { ...base, ...overrides };
}

function scenario(
  device: string,
  state: string,
  overrides: Partial<ExpectedScreenshotScenario> = {},
): ExpectedScreenshotScenario {
  return {
    platform: 'mobile',
    app: 'app-one',
    device,
    state,
    theme: 'light',
    ...overrides,
  };
}

function manifest(
  entries: ScreenshotManifestEntry[],
  expected?: ExpectedScreenshotScenario[],
  overrides: Partial<ScreenshotManifest> = {},
): ScreenshotManifest {
  return {
    schemaVersion: 1,
    generatedAt: '2026-12-21T12:00:00Z',
    expected,
    summary: {
      changed: entries.filter((item) => item.status === 'changed').length,
      new: entries.filter((item) => item.status === 'new').length,
      removed: entries.filter((item) => item.status === 'removed').length,
      unchanged: entries.filter((item) => item.status === 'unchanged').length,
      total: entries.length,
    },
    entries,
    ...overrides,
  };
}

function filters(overrides: Partial<ReportFilters> = {}): ReportFilters {
  return { ...defaultFilters(), ...overrides };
}

describe('matrix view builder', () => {
  it('builds variable device columns, state rows, statuses and exact entry targets', () => {
    const expected: ExpectedScreenshotScenario[] = [
      scenario('desk', 'populated'),
      scenario('tablet', 'populated'),
      scenario('desk', 'populated-dark', { theme: 'dark' }),
      scenario('tablet', 'populated-dark', { theme: 'dark' }),
    ];
    const changed = entry('populated', 'changed');
    const added = entry('populated', 'new', { device: 'tablet' });
    const dark = entry('populated-dark', 'unchanged', { state: 'populated-dark' });
    const removed = entry('removed-state', 'removed');
    const input = manifest([changed, added, dark, removed], expected, {
      capture: { status: 'succeeded', scope: 'full', complete: true },
    });

    const groups = buildMatrixGroups(input, filters());
    expect(groups).toHaveLength(1);
    expect(groups[0].platform).toBe('mobile');
    expect(groups[0].app).toBe('app-one');
    expect(groups[0].devices).toEqual(['desk', 'tablet']);
    expect(groups[0].rows.map((row) => row.state)).toEqual([
      'populated',
      'populated-dark',
      'removed-state',
    ]);
    expect(groups[0].rows.map((row) => row.theme)).toEqual(['light', 'dark', 'light']);

    const populated = groups[0].rows[0];
    expect(populated.cells.map((cell) => [cell.device, cell.label, cell.entry])).toEqual([
      ['desk', 'Changed', changed],
      ['tablet', 'New', added],
    ]);
    const darkRow = groups[0].rows[1];
    expect(darkRow.cells.map((cell) => [cell.label, cell.entry])).toEqual([
      ['Unchanged', dark],
      ['Missing', null],
    ]);
    const removedRow = groups[0].rows[2];
    expect(removedRow.cells.map((cell) => [cell.label, cell.entry])).toEqual([
      ['Removed', removed],
      ['Not present', null],
    ]);
  });

  it('supports theme, device, state, status and empty filters without hardcoded devices', () => {
    const expected = [
      scenario('desk', 'populated'),
      scenario('tablet', 'populated'),
      scenario('desk', 'populated-dark', { theme: 'dark' }),
      scenario('tablet', 'populated-dark', { theme: 'dark' }),
    ];
    const input = manifest(
      [entry('populated', 'changed'), entry('populated-dark', 'unchanged')],
      expected,
    );

    const dark = buildMatrixGroups(input, filters({ themes: ['dark'] }));
    expect(dark).toHaveLength(1);
    expect(dark[0].rows.map((row) => row.state)).toEqual(['populated-dark']);
    expect(dark[0].rows[0].cells).toHaveLength(2);

    const tablet = buildMatrixGroups(input, filters({ devices: ['tablet'] }));
    expect(tablet[0].devices).toEqual(['tablet']);
    expect(tablet[0].rows.every((row) => row.cells.length === 1)).toBe(true);

    const stateFiltered = buildMatrixGroups(input, filters({ states: ['populated'] }));
    expect(stateFiltered[0].rows.map((row) => row.state)).toEqual(['populated']);

    const changedOnly = buildMatrixGroups(input, filters({ statuses: ['changed'] }));
    expect(changedOnly[0].devices).toEqual(['desk']);
    expect(changedOnly[0].rows).toHaveLength(1);
    expect(changedOnly[0].rows[0].cells[0].label).toBe('Changed');
    expect(
      changedOnly[0].rows.every((row) =>
        row.cells.every((cell) => cell.entry?.status === 'changed'),
      ),
    ).toBe(true);

    expect(buildMatrixGroups(input, filters({ apps: ['missing-app'] }))).toEqual([]);
    expect(buildMatrixGroups(input, filters({ platforms: ['web'] }))).toEqual([]);
  });

  it('handles affected-only PR coverage and keeps not-run distinct from missing', () => {
    const expected = [
      scenario('desk', 'populated'),
      scenario('tablet', 'populated'),
      scenario('desk', 'unexecuted', { app: 'app-two' }),
    ];
    const input = manifest([entry('populated', 'changed')], expected, {
      capture: { status: 'succeeded', scope: 'affected', complete: true, apps: ['app-one'] },
    });
    const groups = buildMatrixGroups(input, filters());
    expect(groups.map((group) => group.app)).toEqual(['app-one', 'app-two']);
    expect(groups[0].rows[0].cells.map((cell) => cell.label)).toEqual(['Changed', 'Unknown']);
    expect(groups[1].rows[0].cells[0].label).toBe('Not run');
  });

  it('distinguishes failed, not-applicable, unsupported, unknown, missing and legacy cells', () => {
    const expected = [
      scenario('desk', 'failed-default'),
      scenario('desk', 'not-applicable-state', { outcome: 'not-applicable' }),
      scenario('desk', 'unsupported-state', { outcome: 'unsupported' }),
      scenario('desk', 'not-run-state', { outcome: 'not-run' }),
      scenario('desk', 'unknown-state', { outcome: 'unknown' }),
    ];
    const failed = buildMatrixGroups(
      manifest([entry('removed-state', 'removed')], expected, {
        capture: { status: 'failed', scope: 'full', complete: false },
      }),
      filters(),
    );
    const failedRow = failed[0].rows.find((row) => row.state === 'failed-default');
    expect(failedRow?.cells[0].label).toBe('Failed capture');
    expect(failed[0].rows.find((row) => row.state === 'not-applicable-state')?.cells[0].label).toBe(
      'Not applicable',
    );
    expect(failed[0].rows.find((row) => row.state === 'unsupported-state')?.cells[0].label).toBe(
      'Unsupported',
    );
    expect(failed[0].rows.find((row) => row.state === 'not-run-state')?.cells[0].label).toBe(
      'Not run',
    );
    expect(failed[0].rows.find((row) => row.state === 'unknown-state')?.cells[0].label).toBe(
      'Unknown',
    );

    const missing = buildMatrixGroups(
      manifest([], [scenario('desk', 'expected-state')], {
        capture: { status: 'succeeded', scope: 'full', complete: true },
      }),
      filters(),
    );
    expect(missing[0].rows[0].cells[0].label).toBe('Missing');

    const legacy = buildMatrixGroups(
      manifest([entry('populated', 'unchanged'), entry('populated', 'new', { device: 'tablet' })]),
      filters(),
    );
    expect(isMatrixSuitable(manifest([], []))).toBe(false);
    expect(legacy[0].devices).toEqual(['desk', 'tablet']);
    expect(legacy[0].rows[0].cells.map((cell) => cell.label)).toEqual(['Unchanged', 'New']);
  });

  it('exposes deterministic labels and classes for every matrix outcome', () => {
    expect(matrixOutcomeDisplay('expected-missing')).toEqual({
      label: 'Missing',
      cssClass: 'matrix-status-missing',
    });
    expect(matrixOutcomeDisplay('failed').label).toBe('Failed capture');
    expect(matrixOutcomeDisplay('not-run').label).toBe('Not run');
    expect(matrixOutcomeDisplay('not-applicable').label).toBe('Not applicable');
    expect(matrixOutcomeDisplay('unsupported').label).toBe('Unsupported');
    expect(matrixOutcomeDisplay('unknown').label).toBe('Unknown');
    expect(matrixOutcomeDisplay('not-present').label).toBe('Not present');
    expect(ALL_FILTER).toBe('all');
  });
});
