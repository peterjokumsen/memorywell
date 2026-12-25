import type {
  ExpectedScreenshotScenario,
  ScreenshotManifest,
  ScreenshotManifestEntry,
} from './manifest';

export interface ExpectedCoverageCaptureContext {
  status?: 'succeeded' | 'failed' | 'partial' | 'not-run' | 'unknown';
  scope?: 'full' | 'affected' | 'unknown';
  complete?: boolean;
  apps?: string[];
}

export type CoverageManifest = ScreenshotManifest & {
  capture?: ExpectedCoverageCaptureContext;
};

export type ExpectedCoverageOutcome =
  | 'captured'
  | 'expected-missing'
  | 'failed'
  | 'unsupported'
  | 'not-applicable'
  | 'not-run'
  | 'unknown';

export interface ExpectedCoverageResult {
  scenario: ExpectedScreenshotScenario;
  outcome: ExpectedCoverageOutcome;
  actual: ScreenshotManifestEntry | null;
}

export function scenarioKey(
  scenario: Pick<ExpectedScreenshotScenario, 'platform' | 'app' | 'device' | 'state'>,
): string {
  return `${scenario.platform}/${scenario.app}/${scenario.device}/${scenario.state}`;
}

/**
 * Resolves expected coverage metadata separately from actual image entries.
 * It never invents entries and exposes unknown when outcome metadata is
 * insufficient to establish why a scenario is absent.
 */
export function resolveExpectedCoverage(manifest: CoverageManifest): ExpectedCoverageResult[] {
  const expected = manifest.expected ?? [];
  const actualByKey = new Map<string, ScreenshotManifestEntry>();
  for (const entry of manifest.entries) {
    actualByKey.set(scenarioKey(entry), entry);
  }
  const capture = manifest.capture;
  return expected.map((scenario) => {
    const actual = actualByKey.get(scenarioKey(scenario)) ?? null;
    if (actual) {
      return { scenario, outcome: 'captured', actual };
    }
    switch (scenario.outcome) {
      case 'unsupported':
        return { scenario, outcome: 'unsupported', actual: null };
      case 'not-applicable':
        return { scenario, outcome: 'not-applicable', actual: null };
      case 'not-run':
        return { scenario, outcome: 'not-run', actual: null };
      case 'unknown':
        return { scenario, outcome: 'unknown', actual: null };
      default:
        break;
    }
    if (capture?.status === 'not-run') {
      return { scenario, outcome: 'not-run', actual: null };
    }
    if (capture?.scope === 'affected') {
      if (capture.apps && !capture.apps.includes(scenario.app)) {
        return { scenario, outcome: 'not-run', actual: null };
      }
      return { scenario, outcome: 'unknown', actual: null };
    }
    if (capture?.status === 'failed') {
      return { scenario, outcome: 'failed', actual: null };
    }
    if (
      capture?.status === 'succeeded' ||
      capture?.complete === true ||
      (capture?.status === 'partial' && capture.complete !== undefined)
    ) {
      return { scenario, outcome: 'expected-missing', actual: null };
    }
    return { scenario, outcome: 'unknown', actual: null };
  });
}
