import { existsSync, readdirSync, readFileSync } from 'node:fs';
import { join } from 'node:path';
import type { PerfConfig } from './config';
import { buildReport, writeReports, type PerfReport } from './report';
import { isPerfSample, type ParsedSampleResult, type PerfSample } from './sample';
import { loadTelemetrySummary } from './telemetry';

const TRACE_ID = /^[0-9a-f]{32}$/;

export function readSamplesFromDirectory(directory: string): ParsedSampleResult {
  if (!existsSync(directory)) return { samples: [], invalidFiles: 0 };
  const samples: PerfSample[] = [];
  let invalidFiles = 0;
  for (const entry of readdirSync(directory).sort((left, right) => left.localeCompare(right))) {
    if (!entry.endsWith('.json')) continue;
    try {
      const parsed: unknown = JSON.parse(readFileSync(join(directory, entry), 'utf8'));
      if (isPerfSample(parsed)) {
        samples.push(parsed);
      } else {
        invalidFiles += 1;
      }
    } catch {
      invalidFiles += 1;
    }
  }
  return { samples, invalidFiles };
}

export interface GenerateReportsOptions {
  outputDir: string;
  config: Pick<
    PerfConfig,
    | 'runId'
    | 'baseOrigin'
    | 'authStorageState'
    | 'deploymentRevision'
    | 'deploymentEnvironment'
    | 'repetitions'
    | 'idleWaitMs'
    | 'idleRepetitions'
    | 'telemetryFile'
  >;
  generatedAt?: string;
}

export function generateReports(options: GenerateReportsOptions): {
  report: PerfReport;
  paths: { jsonPath: string; markdownPath: string; htmlPath: string };
} {
  const { samples, invalidFiles } = readSamplesFromDirectory(join(options.outputDir, 'samples'));
  const traceIds = new Set(
    samples
      .flatMap((sample) => sample.traceIds)
      .filter((value): value is string => typeof value === 'string' && TRACE_ID.test(value)),
  );
  const telemetry = loadTelemetrySummary(options.config.telemetryFile, {
    traceIds,
    runRevision: options.config.deploymentRevision,
  });
  const authEnabled = options.config.authStorageState !== null;
  const report = buildReport(
    {
      runId: options.config.runId,
      baseOrigin: options.config.baseOrigin,
      authEnabled,
      authReason: authEnabled ? null : 'PERF_AUTH_STORAGE_STATE was not configured.',
      deploymentRevision: options.config.deploymentRevision,
      deploymentEnvironment: options.config.deploymentEnvironment,
      repetitions: options.config.repetitions,
      idleWaitMs: options.config.idleWaitMs,
      idleRepetitions: options.config.idleRepetitions,
      telemetry,
      generatedAt: options.generatedAt,
      invalidSampleFiles: invalidFiles,
    },
    samples,
  );
  const paths = writeReports(report, options.outputDir);
  return { report, paths };
}
