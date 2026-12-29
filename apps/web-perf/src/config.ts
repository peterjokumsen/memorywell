import { existsSync, realpathSync, statSync } from 'node:fs';
import { dirname, isAbsolute, relative, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

export const WORKSPACE_ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '../../..');

export class PerfConfigError extends Error {
  constructor(message: string) {
    super(message);
    this.name = 'PerfConfigError';
  }
}

export interface PerfConfig {
  baseUrl: string;
  baseOrigin: string;
  outputDir: string;
  runId: string;
  repetitions: number;
  idleWaitMs: number;
  idleRepetitions: number;
  actionTimeoutMs: number;
  navigationTimeoutMs: number;
  authStorageState: string | null;
  deploymentRevision: string | null;
  deploymentEnvironment: string | null;
  telemetryFile: string | null;
}

type Env = Record<string, string | undefined>;

function readDefault(env: Env, key: string): string | undefined {
  const value = env[key]?.trim();
  return value ? value : undefined;
}

function parseBoundedInt(
  env: Env,
  key: string,
  fallback: number,
  minimum: number,
  maximum: number,
): number {
  const raw = readDefault(env, key);
  if (raw === undefined) return fallback;
  if (!/^\d+$/.test(raw)) {
    throw new PerfConfigError(`${key} must be an integer`);
  }
  const value = Number(raw);
  if (value < minimum || value > maximum) {
    throw new PerfConfigError(`${key} must be between ${minimum} and ${maximum}`);
  }
  return value;
}

function parseBaseUrl(env: Env): { baseUrl: string; baseOrigin: string } {
  const raw = readDefault(env, 'PERF_BASE_URL');
  if (raw === undefined) {
    throw new PerfConfigError('PERF_BASE_URL is required (explicit https:// deployed URL)');
  }
  let parsed: URL;
  try {
    parsed = new URL(raw);
  } catch {
    throw new PerfConfigError('PERF_BASE_URL must be a valid URL');
  }
  if (parsed.protocol !== 'https:') {
    throw new PerfConfigError('PERF_BASE_URL must use https://');
  }
  if (parsed.username || parsed.password) {
    throw new PerfConfigError('PERF_BASE_URL must not include credentials');
  }
  if (parsed.search || parsed.hash) {
    throw new PerfConfigError('PERF_BASE_URL must not include query or fragment data');
  }
  if (parsed.pathname !== '/' && parsed.pathname !== '') {
    throw new PerfConfigError('PERF_BASE_URL must be an origin root URL');
  }
  return { baseUrl: parsed.origin, baseOrigin: parsed.origin };
}

function isInsideWorkspace(path: string): boolean {
  const rel = relative(WORKSPACE_ROOT, path);
  return rel === '' || (!rel.startsWith('..') && !isAbsolute(rel));
}

function resolveAuthState(env: Env): string | null {
  const raw = readDefault(env, 'PERF_AUTH_STORAGE_STATE');
  if (raw === undefined) return null;
  const resolved = isAbsolute(raw) ? raw : resolve(WORKSPACE_ROOT, raw);
  if (!existsSync(resolved) || !statSync(resolved).isFile()) {
    throw new PerfConfigError('PERF_AUTH_STORAGE_STATE must point to an existing file');
  }
  const real = realpathSync(resolved);
  if (isInsideWorkspace(real)) {
    throw new PerfConfigError(
      'PERF_AUTH_STORAGE_STATE must live outside the repository and never be committed',
    );
  }
  return real;
}

function parseRevision(env: Env): string | null {
  const raw = readDefault(env, 'PERF_DEPLOYMENT_REVISION');
  if (raw === undefined) return null;
  if (!/^[0-9a-f]{7,40}$/i.test(raw)) {
    throw new PerfConfigError('PERF_DEPLOYMENT_REVISION must be a 7-40 character hex revision');
  }
  return raw.toLowerCase();
}

function parseEnvironment(env: Env): string | null {
  const raw = readDefault(env, 'PERF_DEPLOYMENT_ENVIRONMENT');
  if (raw === undefined) return null;
  if (!/^[a-z0-9][a-z0-9-]{0,31}$/i.test(raw)) {
    throw new PerfConfigError('PERF_DEPLOYMENT_ENVIRONMENT must be a short environment name');
  }
  return raw.toLowerCase();
}

function parseRunId(env: Env): string {
  const raw = readDefault(env, 'PERF_RUN_ID');
  if (raw === undefined) {
    return new Date().toISOString().replace(/[:.]/g, '-');
  }
  if (!/^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$/.test(raw)) {
    throw new PerfConfigError('PERF_RUN_ID must be 1-64 safe filename characters');
  }
  return raw;
}

function parseOutputDir(env: Env, runId: string): string {
  const raw = readDefault(env, 'PERF_OUTPUT_DIR');
  if (raw === undefined) {
    return resolve(WORKSPACE_ROOT, 'dist/performance', runId);
  }
  return isAbsolute(raw) ? raw : resolve(WORKSPACE_ROOT, raw);
}

function parseTelemetryFile(env: Env): string | null {
  const raw = readDefault(env, 'PERF_TELEMETRY_FILE');
  if (raw === undefined) return null;
  return isAbsolute(raw) ? raw : resolve(WORKSPACE_ROOT, raw);
}

export function loadPerfConfig(env: Env = process.env): PerfConfig {
  const { baseUrl, baseOrigin } = parseBaseUrl(env);
  const runId = parseRunId(env);
  return {
    baseUrl,
    baseOrigin,
    runId,
    outputDir: parseOutputDir(env, runId),
    repetitions: parseBoundedInt(env, 'PERF_REPETITIONS', 3, 1, 10),
    idleWaitMs: parseBoundedInt(env, 'PERF_IDLE_WAIT_MS', 60_000, 0, 300_000),
    idleRepetitions: parseBoundedInt(env, 'PERF_IDLE_REPETITIONS', 1, 1, 3),
    actionTimeoutMs: parseBoundedInt(env, 'PERF_ACTION_TIMEOUT_MS', 15_000, 1_000, 60_000),
    navigationTimeoutMs: parseBoundedInt(env, 'PERF_NAVIGATION_TIMEOUT_MS', 30_000, 1_000, 120_000),
    authStorageState: resolveAuthState(env),
    deploymentRevision: parseRevision(env),
    deploymentEnvironment: parseEnvironment(env),
    telemetryFile: parseTelemetryFile(env),
  };
}
