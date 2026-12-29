import type { DashboardReport } from './dashboard-report';
import { DASHBOARD_KIND, DASHBOARD_SCHEMA_VERSION } from './dashboard-report';

const SHA = '2116b7dfd4fd3a41700938629fa3d714d649aabe';
const BASE = 'e60bba6f39e598f6b4e5bfa8a6facc14fe1286a3';

function dashboardBase(): DashboardReport {
  return {
    schemaVersion: DASHBOARD_SCHEMA_VERSION,
    kind: DASHBOARD_KIND,
    generatedAt: '2026-12-25T10:00:00Z',
    repository: 'peterjokumsen/memorywell',
    status: 'success',
    reportingStatus: 'complete',
    noAffected: false,
    run: {
      id: 51279026798,
      attempt: 1,
      url: 'https://github.com/peterjokumsen/memorywell/actions/runs/51279026798',
      event: 'pull_request',
      workflow: 'ci',
      status: 'completed',
      conclusion: 'success',
      title: 'feat(ci): add dashboard report',
      elapsedSeconds: 496,
    },
    candidate: {
      sha: SHA,
      ref: 'feat/349-ci-dashboard',
      baseRef: 'main',
      baseSha: BASE,
      pullRequest: 343,
    },
    scope: {
      mode: 'affected',
      reason: 'pr-cumulative',
      validationMode: 'affected',
      validationReason: 'pr-cumulative',
      base: BASE,
      head: SHA,
      incrementalBase: BASE,
      cumulativeBase: BASE,
      incremental: {
        mode: 'affected',
        base: BASE,
        head: SHA,
        reason: 'pr-incremental',
        status: 'planned',
        planStatus: 'planned',
        targets: ['build', 'lint', 'test:coverage'],
        taskCount: 69,
        affectedProjects: ['web-dashboard', 'screenshot-report', 'ci-cli'],
        affectedProjectCount: 3,
        affectedProjectsKnown: true,
        affectedProjectsTruncated: false,
        e2eWebStatus: 'applicable',
        e2eBffStatus: 'not-applicable',
      },
      cumulative: {
        mode: 'affected',
        base: BASE,
        head: SHA,
        reason: 'pr-cumulative',
        status: 'planned',
        planStatus: 'planned',
        targets: ['test:coverage'],
        taskCount: 21,
        affectedProjects: ['web-dashboard', 'screenshot-report', 'ci-cli'],
        affectedProjectCount: 3,
        affectedProjectsKnown: true,
        affectedProjectsTruncated: false,
        e2eWebStatus: null,
        e2eBffStatus: null,
      },
      overlap: {
        available: true,
        overlapProjectCount: 3,
        cumulativeOnlyProjectCount: 0,
        cumulativeOnlyProjects: [],
      },
    },
    gate: {
      status: 'success',
      authoritative: true,
      required: true,
      failedJobs: [],
      results: [
        { job: 'validate', result: 'success', status: 'success', required: true, reason: null },
        { job: 'web-e2e', result: 'success', status: 'success', required: true, reason: null },
        { job: 'bff-e2e', result: 'success', status: 'success', required: true, reason: null },
        { job: 'sonar', result: 'success', status: 'success', required: true, reason: null },
      ],
    },
    checks: [
      {
        id: 'nx-validation',
        label: 'Unified Nx validation',
        producer: 'validate',
        required: true,
        status: 'success',
        reason: null,
        durationSeconds: 194,
      },
      {
        id: 'pre-commit',
        label: 'Fast pre-commit hooks',
        producer: 'validate',
        required: true,
        status: 'success',
        reason: null,
        durationSeconds: null,
      },
      {
        id: 'visual-baseline',
        label: 'Screenshot baseline selection',
        producer: 'web-e2e',
        required: false,
        status: 'success',
        reason: null,
        durationSeconds: null,
      },
    ],
    nx: {
      status: 'available',
      reason: null,
      executionMode: 'local',
      executionReason: 'Non-distributed local Nx execution.',
      cloud: { state: 'disabled', reason: 'NX_NO_CLOUD=true.', runUrl: '' },
      aggregate: {
        total: 69,
        passed: 69,
        failed: 0,
        skipped: 0,
        cancelled: 0,
        unknown: 0,
        localCacheHits: 0,
        remoteCacheHits: 7,
        cacheMisses: 60,
        nonCacheable: 2,
        unknownCache: 0,
        cacheableObserved: 67,
        cacheHitRatePercent: 10.45,
        cacheHitRateDenominator:
          'cacheableObserved (localCacheHits + remoteCacheHits + cacheMisses)',
        tasksAvailable: true,
        tasksTruncated: false,
        incompatibleData: false,
        availableInvocations: 1,
        unavailableInvocations: 0,
        incompleteInvocations: 0,
      },
      invocations: [
        {
          id: 'nx-validation',
          mode: 'local',
          scope: 'affected',
          durationSeconds: 194,
          exitCode: 0,
          available: true,
          metadataComplete: true,
          unavailableReason: null,
          summary: {
            total: 69,
            passed: 69,
            failed: 0,
            skipped: 0,
            cancelled: 0,
            unknown: 0,
            localCacheHits: 0,
            remoteCacheHits: 7,
            cacheMisses: 60,
            nonCacheable: 2,
            unknownCache: 0,
            cacheableObserved: 67,
            cacheHitRatePercent: 10.45,
            cacheHitRateDenominator:
              'cacheableObserved (localCacheHits + remoteCacheHits + cacheMisses)',
            tasksAvailable: true,
            tasksTruncated: false,
            incompatibleData: false,
            availableInvocations: 1,
            unavailableInvocations: 0,
            incompleteInvocations: 0,
          },
          tasks: [
            {
              id: 'screenshot-report:build',
              project: 'screenshot-report',
              target: 'build',
              status: 'success',
              cache: 'remote-hit',
              durationSeconds: null,
            },
            {
              id: 'web-integrations:build',
              project: 'web-integrations',
              target: 'build',
              status: 'success',
              cache: 'miss',
              durationSeconds: 15.4,
            },
          ],
        },
      ],
      slowestTasks: [
        {
          id: 'web-integrations:build',
          project: 'web-integrations',
          target: 'build',
          status: 'success',
          cache: 'miss',
          durationSeconds: 15.4,
        },
        {
          id: 'web-shell:test:coverage',
          project: 'web-shell',
          target: 'test:coverage',
          status: 'success',
          cache: 'miss',
          durationSeconds: 14.2,
        },
      ],
      failedTasks: [],
      byProject: [
        { name: 'web-dashboard', tasks: 3, failed: 0, cacheHits: 0, cacheMisses: 3 },
        { name: 'screenshot-report', tasks: 3, failed: 0, cacheHits: 1, cacheMisses: 2 },
      ],
      byTarget: [
        { name: 'lint', tasks: 28, failed: 0, cacheHits: 1, cacheMisses: 27 },
        { name: 'test:coverage', tasks: 21, failed: 0, cacheHits: 4, cacheMisses: 17 },
      ],
      timeline: {
        status: 'available',
        reason: null,
        spanSeconds: 180,
        peakConcurrency: 2,
        summedTaskSeconds: 320,
        unaccountedWallSeconds: 14,
      },
      criticalPath: {
        status: 'available',
        reason: null,
        durationSeconds: 174,
        basis: 'nx-task-graph',
        path: ['screenshot-report:test:coverage', 'screenshot-report:build'],
      },
      resourceUsage: {
        status: 'unavailable',
        mode: 'non-distributed',
        reason: 'Raw resource metrics were not collected.',
        source: 'nx-cloud-local-metrics',
        sampleCount: null,
      },
      workers: { requested: null, started: null, stopReason: '' },
      credits: {
        measured: null,
        estimateCredits: 510,
        estimateKind: 'estimate',
        reason: 'Published BYO CI pricing snapshot.',
      },
    },
    tests: [
      {
        id: 'web-e2e',
        label: 'Web E2E tests',
        platform: 'angular',
        producer: 'web-e2e',
        status: 'passed',
        total: 203,
        passed: 199,
        failed: 0,
        skipped: 4,
        reason: null,
        projects: [
          {
            project: 'web-dashboard',
            status: 'passed',
            total: 42,
            passed: 42,
            failed: 0,
            skipped: 0,
          },
        ],
      },
      {
        id: 'bff-e2e',
        label: 'BFF E2E tests',
        platform: 'python',
        producer: 'bff-e2e',
        status: 'passed',
        total: 6,
        passed: 6,
        failed: 0,
        skipped: 0,
        reason: null,
      },
      {
        id: 'workspace-tests',
        label: 'Workspace tests',
        platform: 'workspace',
        producer: 'validate',
        status: 'not-collected',
        total: null,
        passed: null,
        failed: null,
        skipped: null,
        reason:
          'No structured workspace JUnit report was produced; existing coverage artifacts do not contain test counts.',
      },
    ],
    coverage: {
      status: 'available',
      reason: null,
      groups: [
        {
          id: 'python-backend',
          label: 'Python backend',
          status: 'available',
          source: 'ci-reports/coverage-python-backend.json',
          totals: {
            linePercent: 45.12,
            branchPercent: 36.57,
            linesCovered: 8043,
            linesTotal: 17827,
            branchesCovered: 2657,
            branchesTotal: 7266,
          },
          reports: [
            {
              name: 'backends-core',
              linePercent: 80.3,
              branchPercent: 65.89,
              linesCovered: 2951,
              linesTotal: 3675,
              branchesCovered: 987,
              branchesTotal: 1498,
            },
          ],
          reason: null,
        },
        {
          id: 'web-agnostic',
          label: 'Web and agnostic libs',
          status: 'available',
          source: 'ci-reports/coverage-web.json',
          totals: {
            linePercent: 92.61,
            branchPercent: 83.62,
            linesCovered: 3357,
            linesTotal: 3625,
            branchesCovered: 1828,
            branchesTotal: 2186,
          },
          reports: [
            {
              name: 'screenshot-report',
              linePercent: 93.49,
              branchPercent: 84.67,
              linesCovered: 1708,
              linesTotal: 1827,
              branchesCovered: 972,
              branchesTotal: 1148,
            },
          ],
          reason: null,
        },
      ],
    },
    sonar: {
      status: 'success',
      gateStatus: 'OK',
      analysisId: '0fa6ac27-2d3d-4701-9b60-93b69d2164b9',
      projectKey: 'peterjokumsen_memorywell',
      reason: null,
      dashboardUrl:
        'https://sonarcloud.io/dashboard?id=peterjokumsen_memorywell&analysisId=0fa6ac27-2d3d-4701-9b60-93b69d2164b9',
    },
    visual: {
      status: 'compared',
      scope: 'affected',
      reason: null,
      baseline: {
        status: 'valid',
        label: 'nightly-e2e.yml run #100',
        reason: null,
        provenance: {
          runId: 100,
          runUrl: 'https://github.com/peterjokumsen/memorywell/actions/runs/100',
          commit: '86217e874ad6932c3656b8d6ba2f372d2d760d5b',
          branch: 'main',
          pullRequest: null,
          capturedAt: '2026-12-22T09:44:15Z',
          status: 'succeeded',
          scope: 'full',
        },
      },
      capture: { status: 'succeeded', scope: 'affected', complete: true },
      comparison: {
        status: 'compared',
        complete: true,
        comparable: true,
        reason: null,
        counts: { changed: 38, new: 54, removed: 0, unchanged: 42 },
      },
      counts: { changed: 38, new: 54, removed: 0, unchanged: 42 },
    },
    timings: {
      status: 'available',
      elapsedSeconds: 496,
      completedJobSeconds: 1011,
      reason: null,
      jobs: [
        {
          id: 158401862453,
          name: 'E2E (web)',
          conclusion: 'success',
          durationSeconds: 356,
          url: 'https://github.com/peterjokumsen/memorywell/actions/runs/51279026798/job/158401862453',
        },
        {
          id: 158401862566,
          name: 'Validate workspace',
          conclusion: 'success',
          durationSeconds: 301,
          url: 'https://github.com/peterjokumsen/memorywell/actions/runs/51279026798/job/158401862566',
        },
      ],
    },
    diagnostics: [],
    links: [
      {
        label: 'Workflow run',
        url: 'https://github.com/peterjokumsen/memorywell/actions/runs/51279026798',
        kind: 'run',
      },
      {
        label: 'Screenshot gallery',
        url: 'https://peterjokumsen.github.io/memorywell/pr/343/',
        kind: 'pages',
      },
      {
        label: 'SonarCloud dashboard',
        url: 'https://sonarcloud.io/dashboard?id=peterjokumsen_memorywell&analysisId=0fa6ac27-2d3d-4701-9b60-93b69d2164b9',
        kind: 'check',
      },
    ],
    producers: [
      { producer: 'validate', label: 'Validate Nx workspace', status: 'success' },
      { producer: 'required', label: 'Required', status: 'success' },
    ],
  };
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function merge<T>(base: T, patch: unknown): T {
  if (!isRecord(base) || !isRecord(patch)) {
    return (patch === undefined ? base : (patch as T)) as T;
  }
  const result: Record<string, unknown> = { ...base };
  for (const [key, value] of Object.entries(patch)) {
    result[key] = key in result ? merge(result[key], value) : value;
  }
  return result as T;
}

export type DashboardFixturePatch = {
  [Key in keyof DashboardReport]?: DashboardReport[Key] extends object
    ? Partial<DashboardReport[Key]>
    : DashboardReport[Key];
};

export function makeDashboardFixture(patch: Record<string, unknown> = {}): DashboardReport {
  return merge(dashboardBase(), patch);
}

export const GREEN_DASHBOARD_FIXTURE = dashboardBase();

export const FAILED_DASHBOARD_FIXTURE = makeDashboardFixture({
  status: 'failure',
  run: { conclusion: 'failure' },
  gate: {
    status: 'failure',
    failedJobs: ['validate'],
    results: [
      {
        job: 'validate',
        result: 'failure',
        status: 'failure',
        required: true,
        reason: 'Nx validation failed.',
      },
      { job: 'web-e2e', result: 'success', status: 'success', required: true, reason: null },
      { job: 'bff-e2e', result: 'success', status: 'success', required: true, reason: null },
      { job: 'sonar', result: 'success', status: 'success', required: true, reason: null },
    ],
  },
  checks: [
    {
      id: 'nx-validation',
      label: 'Unified Nx validation',
      producer: 'validate',
      required: true,
      status: 'failure',
      reason: '2 Nx tasks failed.',
      durationSeconds: 194,
    },
    {
      id: 'pre-commit',
      label: 'Fast pre-commit hooks',
      producer: 'validate',
      required: true,
      status: 'success',
      reason: null,
      durationSeconds: null,
    },
  ],
  nx: {
    status: 'available',
    aggregate: {
      total: 69,
      passed: 67,
      failed: 2,
      cacheMisses: 60,
      cacheHitRatePercent: 10.45,
    },
    invocations: [
      {
        id: 'nx-validation',
        mode: 'local',
        scope: 'affected',
        durationSeconds: 194,
        exitCode: 1,
        available: true,
        metadataComplete: true,
        unavailableReason: null,
        summary: {
          total: 69,
          passed: 67,
          failed: 2,
          skipped: 0,
          cancelled: 0,
          unknown: 0,
          localCacheHits: 0,
          remoteCacheHits: 7,
          cacheMisses: 60,
          nonCacheable: 2,
          unknownCache: 0,
          cacheableObserved: 67,
          cacheHitRatePercent: 10.45,
          cacheHitRateDenominator:
            'cacheableObserved (localCacheHits + remoteCacheHits + cacheMisses)',
          tasksAvailable: true,
          tasksTruncated: false,
          incompatibleData: false,
          availableInvocations: 1,
          unavailableInvocations: 0,
          incompleteInvocations: 0,
        },
        tasks: [
          {
            id: 'web-dashboard:test:coverage',
            project: 'web-dashboard',
            target: 'test:coverage',
            status: 'failure',
            cache: 'miss',
            durationSeconds: 22.5,
          },
        ],
      },
    ],
    slowestTasks: [
      {
        id: 'web-dashboard:test:coverage',
        project: 'web-dashboard',
        target: 'test:coverage',
        status: 'failure',
        cache: 'miss',
        durationSeconds: 22.5,
      },
    ],
    failedTasks: [
      {
        id: 'web-dashboard:test:coverage',
        project: 'web-dashboard',
        target: 'test:coverage',
        status: 'failure',
        cache: 'miss',
        durationSeconds: 22.5,
      },
    ],
    byProject: [
      { name: 'web-dashboard', tasks: 3, failed: 1, cacheHits: 0, cacheMisses: 3 },
      { name: 'screenshot-report', tasks: 3, failed: 1, cacheHits: 1, cacheMisses: 2 },
    ],
  },
  diagnostics: [
    {
      severity: 'error',
      code: 'gate-failed',
      message: 'Required gate failed because validate did not succeed.',
      checkId: null,
      url: null,
    },
  ],
});

export const NO_SCREENSHOT_DASHBOARD_FIXTURE = makeDashboardFixture({
  candidate: { pullRequest: 455 },
  visual: {
    status: 'not-applicable',
    scope: 'affected',
    reason: 'No affected web apps required screenshot capture.',
    baseline: {
      status: 'unavailable',
      label: 'not captured',
      reason: 'Screenshot capture did not run.',
      provenance: null,
    },
    capture: { status: 'not-run', scope: 'affected', complete: false },
    comparison: {
      status: 'not-run',
      complete: false,
      comparable: false,
      reason: 'Screenshot comparison did not run.',
      counts: null,
    },
    counts: null,
  },
  links: [
    {
      label: 'Workflow run',
      url: 'https://github.com/peterjokumsen/memorywell/actions/runs/51279026798',
      kind: 'run',
    },
    {
      label: 'CI dashboard',
      url: 'https://peterjokumsen.github.io/memorywell/pr/455/',
      kind: 'pages',
    },
  ],
});

export const NO_AFFECTED_DASHBOARD_FIXTURE = makeDashboardFixture({
  noAffected: true,
  scope: {
    incremental: {
      affectedProjects: [],
      affectedProjectCount: 0,
      taskCount: 0,
      targets: [],
    },
    cumulative: {
      affectedProjects: [],
      affectedProjectCount: 0,
      taskCount: 0,
      targets: [],
    },
    overlap: {
      available: true,
      overlapProjectCount: 0,
      cumulativeOnlyProjectCount: 0,
      cumulativeOnlyProjects: [],
    },
  },
  nx: {
    status: 'available',
    executionMode: 'no-op',
    executionReason: 'No affected Nx projects in scope; local no-op.',
    aggregate: {
      total: 0,
      passed: 0,
      failed: 0,
      skipped: 0,
      cancelled: 0,
      unknown: 0,
      localCacheHits: 0,
      remoteCacheHits: 0,
      cacheMisses: 0,
      nonCacheable: 0,
      unknownCache: 0,
      cacheableObserved: 0,
      cacheHitRatePercent: null,
      tasksAvailable: true,
    },
    invocations: [],
    slowestTasks: [],
    failedTasks: [],
    byProject: [],
    byTarget: [],
  },
});

export const PARTIAL_DASHBOARD_FIXTURE = makeDashboardFixture({
  reportingStatus: 'partial',
  status: 'failure',
  scope: {
    incremental: {
      affectedProjectsKnown: false,
      affectedProjects: [],
      affectedProjectCount: null,
      affectedProjectsTruncated: false,
    },
  },
  nx: {
    status: 'partial',
    reason: 'Partial Nx metadata; unavailable invocation was explicit.',
    aggregate: {
      tasksAvailable: true,
      incompatibleData: true,
      availableInvocations: 1,
      unavailableInvocations: 1,
    },
  },
  visual: {
    status: 'unavailable',
    baseline: {
      status: 'unavailable',
      label: 'unavailable (baseline artifact missing or expired)',
      reason: 'Baseline artifact was not available.',
      provenance: null,
    },
    comparison: {
      status: 'unavailable',
      complete: false,
      comparable: false,
      reason: 'Baseline is unavailable; comparison counts are not reported.',
      counts: null,
    },
    counts: null,
  },
});
