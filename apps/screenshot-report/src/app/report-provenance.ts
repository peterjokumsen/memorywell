import type {
  CaptureScope,
  CaptureStatus,
  ComparisonStatus,
  ScreenshotManifest,
  ScreenshotRunProvenance,
} from './manifest';

export type NoticeTone = 'info' | 'warning' | 'error';

export interface ReportNotice {
  tone: NoticeTone;
  title: string;
  body: string;
}

export interface ReportOverview {
  captureStatus: CaptureStatus;
  captureStatusLabel: string;
  captureScope: CaptureScope;
  captureScopeLabel: string;
  captureCompleteLabel: string;
  comparisonStatus: ComparisonStatus;
  comparisonStatusLabel: string;
  comparisonCompleteLabel: string;
  currentRun: ScreenshotRunProvenance | null;
  baselineRun: ScreenshotRunProvenance | null;
  baselineLabel: string | null;
  notices: ReportNotice[];
}

const CAPTURE_STATUS_LABELS: Record<CaptureStatus, string> = {
  succeeded: 'Succeeded',
  failed: 'Failed',
  partial: 'Partial',
  'not-run': 'Not run',
  unknown: 'Unknown',
};

const COMPARISON_STATUS_LABELS: Record<ComparisonStatus, string> = {
  compared: 'Compared',
  'awaiting-baseline': 'Awaiting baseline',
  unavailable: 'Unavailable',
  failed: 'Failed',
  'not-run': 'Not run',
  unknown: 'Unknown',
};

const CAPTURE_SCOPE_LABELS: Record<CaptureScope, string> = {
  full: 'Full capture',
  affected: 'Affected apps only (PR scope)',
  unknown: 'Unknown',
};

export function resolveReportOverview(manifest: ScreenshotManifest): ReportOverview {
  const baselineLabel = manifest.baseline?.label?.trim() || null;
  const baselineMissing = !baselineLabel || /none|no baseline|missing/i.test(baselineLabel);
  const captureStatus = manifest.capture?.status ?? 'unknown';
  const captureScope = manifest.capture?.scope ?? 'unknown';
  const comparisonStatus =
    manifest.comparison?.status ?? (baselineMissing ? 'awaiting-baseline' : 'unknown');
  const currentRun = manifest.current ?? manifest.capture?.run ?? manifest.comparison?.run ?? null;
  const baselineRun = manifest.baseline?.run ?? null;
  const notices: ReportNotice[] = [];

  if (captureStatus === 'failed' && manifest.entries.length > 0) {
    notices.push({
      tone: 'error',
      title: 'Capture failed',
      body: 'The capture job reported a failure; only the screenshots that were produced are listed.',
    });
  }
  if (captureStatus === 'partial' || manifest.capture?.complete === false) {
    notices.push({
      tone: 'warning',
      title: 'Incomplete capture',
      body: 'Some expected screenshots were not captured or failed; this report is partial.',
    });
  }
  if (comparisonStatus === 'awaiting-baseline') {
    notices.push({
      tone: 'warning',
      title: 'Awaiting baseline',
      body: 'No successful baseline was found yet. New screenshots are not regressions.',
    });
  } else if (comparisonStatus === 'unavailable') {
    notices.push({
      tone: 'warning',
      title: 'Comparison unavailable',
      body: 'The baseline artifact was missing or expired, so screenshot differences were not compared.',
    });
  } else if (comparisonStatus === 'failed') {
    notices.push({
      tone: 'error',
      title: 'Comparison failed',
      body: 'Screenshot comparison could not complete for this run.',
    });
  } else if (comparisonStatus === 'not-run') {
    notices.push({
      tone: 'info',
      title: 'Comparison not run',
      body: 'Screenshot comparison did not run for this report.',
    });
  }
  if (comparisonStatus !== 'compared' && manifest.comparison?.complete === false) {
    notices.push({
      tone: 'info',
      title: 'Incomplete comparison',
      body: 'Comparison completeness is reported separately from capture completeness.',
    });
  }
  if (captureScope === 'affected') {
    notices.push({
      tone: 'info',
      title: 'Affected apps only',
      body: 'This run covers affected apps only and does not claim full app coverage.',
    });
  }
  if (manifest.entries.length === 0) {
    if (captureStatus === 'failed') {
      notices.push({
        tone: 'error',
        title: 'Capture failed',
        body: 'The capture job failed and produced zero screenshots.',
      });
    } else {
      notices.push({
        tone: 'info',
        title: 'No screenshot entries',
        body:
          captureStatus === 'not-run'
            ? 'Capture was not run for this report.'
            : 'This report contains zero screenshot entries; capture outcome is unknown unless metadata says otherwise.',
      });
    }
  }

  return {
    captureStatus,
    captureStatusLabel: CAPTURE_STATUS_LABELS[captureStatus],
    captureScope,
    captureScopeLabel: CAPTURE_SCOPE_LABELS[captureScope],
    captureCompleteLabel: completenessLabel(manifest.capture?.complete),
    comparisonStatus,
    comparisonStatusLabel: COMPARISON_STATUS_LABELS[comparisonStatus],
    comparisonCompleteLabel: completenessLabel(manifest.comparison?.complete),
    currentRun,
    baselineRun,
    baselineLabel,
    notices,
  };
}

export function completenessLabel(value: boolean | undefined): string {
  if (value === true) return 'Complete';
  if (value === false) return 'Incomplete';
  return 'Unknown';
}

export function safeRunUrl(value: string | undefined): string | null {
  if (!value) return null;
  try {
    const url = new URL(value);
    if (url.protocol !== 'https:' && url.protocol !== 'http:') return null;
    return value;
  } catch {
    return null;
  }
}

export function displayRunValue(value: string | number | undefined): string {
  if (value === undefined || value === null || value === '') return 'Unknown';
  return String(value);
}
