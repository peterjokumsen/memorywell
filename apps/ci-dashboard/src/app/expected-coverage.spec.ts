import { describe, expect, it } from 'vitest';
import { resolveExpectedCoverage, scenarioKey, type CoverageManifest } from './expected-coverage';
import { summarizeEntries, type ExpectedScreenshotScenario } from './manifest';

const expected: ExpectedScreenshotScenario[] = [
  {
    platform: 'web',
    app: 'web-dashboard',
    device: 'desktop-chrome',
    state: 'populated',
    theme: 'light',
  },
  {
    platform: 'web',
    app: 'web-dashboard',
    device: 'desktop-chrome',
    state: 'populated-dark',
    theme: 'dark',
  },
  {
    platform: 'web',
    app: 'web-dashboard',
    device: 'pixel-7',
    state: 'mobile-only',
    theme: 'light',
    outcome: 'not-applicable',
  },
  {
    platform: 'web',
    app: 'web-review',
    device: 'desktop-chrome',
    state: 'pending',
    theme: 'light',
    outcome: 'unsupported',
  },
  {
    platform: 'web',
    app: 'web-integrations',
    device: 'desktop-chrome',
    state: 'ready',
    theme: 'light',
    outcome: 'not-run',
  },
];

function manifest(overrides: Partial<CoverageManifest> = {}): CoverageManifest {
  const entries = overrides.entries ?? [
    {
      platform: 'web' as const,
      app: 'web-dashboard',
      device: 'desktop-chrome',
      state: 'populated',
      status: 'unchanged' as const,
      images: { current: 'images/current/web-dashboard/desktop-chrome/populated.png' },
    },
  ];
  return {
    schemaVersion: 1,
    generatedAt: '2026-12-21T12:00:00Z',
    summary: summarizeEntries(entries),
    entries,
    expected,
    ...overrides,
  };
}

describe('expected screenshot coverage resolution', () => {
  it('matches actual entries and exposes explicit unsupported/not-applicable/not-run outcomes separately', () => {
    const results = resolveExpectedCoverage(manifest());
    expect(results.map((result) => result.outcome)).toEqual([
      'captured',
      'unknown',
      'not-applicable',
      'unsupported',
      'not-run',
    ]);
    expect(results[0].actual?.state).toBe('populated');
    expect(manifest().entries).toHaveLength(1);
    expect(scenarioKey(expected[0])).toBe('web/web-dashboard/desktop-chrome/populated');
  });

  it('distinguishes failed, expected-missing, not-run and unknown absent scenarios', () => {
    const failed = resolveExpectedCoverage(
      manifest({ capture: { status: 'failed', scope: 'full', complete: false } }),
    );
    expect(failed.map((result) => result.outcome)).toEqual([
      'captured',
      'failed',
      'not-applicable',
      'unsupported',
      'not-run',
    ]);

    const succeeded = resolveExpectedCoverage(
      manifest({ capture: { status: 'succeeded', scope: 'full', complete: true } }),
    );
    expect(succeeded[1].outcome).toBe('expected-missing');

    const affected = resolveExpectedCoverage(
      manifest({ capture: { status: 'succeeded', scope: 'affected', apps: [] } }),
    );
    expect(affected[1].outcome).toBe('not-run');

    const affectedAppOnly = resolveExpectedCoverage(
      manifest({ capture: { status: 'succeeded', scope: 'affected', apps: ['web-dashboard'] } }),
    );
    expect(affectedAppOnly[1].outcome).toBe('unknown');

    const legacy = resolveExpectedCoverage(manifest());
    expect(legacy[1].outcome).toBe('unknown');
  });

  it('does not manufacture image entries for missing expected scenarios', () => {
    const input = manifest();
    const results = resolveExpectedCoverage(input);
    expect(results.filter((result) => result.actual !== null)).toHaveLength(1);
    expect(input.entries).toHaveLength(1);
    expect(input.summary.total).toBe(1);
  });
});
