import { describe, expect, it } from 'vitest';
import {
  DASHBOARD_KIND,
  DASHBOARD_SCHEMA_VERSION,
  validateDashboardReport,
} from './dashboard-report';
import {
  FAILED_DASHBOARD_FIXTURE,
  GREEN_DASHBOARD_FIXTURE,
  NO_AFFECTED_DASHBOARD_FIXTURE,
  NO_SCREENSHOT_DASHBOARD_FIXTURE,
  PARTIAL_DASHBOARD_FIXTURE,
  makeDashboardFixture,
} from './fixtures';

describe('dashboard report contract', () => {
  it('validates all synthetic report fixtures', () => {
    for (const fixture of [
      GREEN_DASHBOARD_FIXTURE,
      FAILED_DASHBOARD_FIXTURE,
      NO_SCREENSHOT_DASHBOARD_FIXTURE,
      NO_AFFECTED_DASHBOARD_FIXTURE,
      PARTIAL_DASHBOARD_FIXTURE,
    ]) {
      const result = validateDashboardReport(fixture);
      expect(result.valid, result.errors.join('; ')).toBe(true);
    }
  });

  it('rejects wrong schema/kind, malformed fields and unsafe links', () => {
    const invalidCases: unknown[] = [
      null,
      { ...GREEN_DASHBOARD_FIXTURE, schemaVersion: 2 },
      { ...GREEN_DASHBOARD_FIXTURE, kind: 'other' },
      makeDashboardFixture({
        links: [
          {
            label: 'unsafe',
            url: 'javascript:alert(1)',
            kind: 'run',
          },
        ],
      }),
      makeDashboardFixture({
        checks: [
          {
            id: 'x',
            label: 'x',
            producer: 'validate',
            required: true,
            status: 'not-a-status',
            reason: null,
            durationSeconds: null,
          },
        ],
      }),
      makeDashboardFixture({
        run: { elapsedSeconds: -4 },
      }),
      makeDashboardFixture({
        scope: {
          incremental: {
            affectedProjects: ['ok', 'bad\u0000name'],
          },
        },
      }),
      makeDashboardFixture({
        nx: {
          aggregate: {
            total: -1,
          },
        },
      }),
      makeDashboardFixture({
        tests: [{ ...GREEN_DASHBOARD_FIXTURE.tests[0], projects: 'bad' }],
      }),
      makeDashboardFixture({
        tests: [{ ...GREEN_DASHBOARD_FIXTURE.tests[0], projects: [42] }],
      }),
      makeDashboardFixture({
        tests: [
          {
            ...GREEN_DASHBOARD_FIXTURE.tests[0],
            projects: [{ project: 'web-dashboard' }],
          },
        ],
      }),
      makeDashboardFixture({
        tests: [
          {
            ...GREEN_DASHBOARD_FIXTURE.tests[0],
            projects: [
              {
                project: 42,
                status: 'passed',
                total: -1,
                passed: 0,
                failed: 0,
                skipped: 0,
              },
            ],
          },
        ],
      }),
      makeDashboardFixture({
        tests: [
          {
            ...GREEN_DASHBOARD_FIXTURE.tests[0],
            projects: [
              { ...GREEN_DASHBOARD_FIXTURE.tests[0].projects![0], project: 'x'.repeat(200) },
            ],
          },
        ],
      }),
    ];
    for (const value of invalidCases) {
      const result = validateDashboardReport(value);
      expect(result.valid).toBe(false);
      expect(result.report).toBeNull();
      expect(result.errors.length).toBeGreaterThan(0);
    }
  });

  it('pins the versioned public contract identity', () => {
    expect(GREEN_DASHBOARD_FIXTURE.schemaVersion).toBe(DASHBOARD_SCHEMA_VERSION);
    expect(GREEN_DASHBOARD_FIXTURE.kind).toBe(DASHBOARD_KIND);
    expect(GREEN_DASHBOARD_FIXTURE.nx.aggregate.cacheHitRatePercent).toBe(10.45);
    expect(GREEN_DASHBOARD_FIXTURE.tests.map((item) => item.status)).toContain('not-collected');
  });
});
