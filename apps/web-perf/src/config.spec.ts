import { mkdtempSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { afterEach, describe, expect, it } from 'vitest';
import { loadPerfConfig, PerfConfigError, WORKSPACE_ROOT } from './config';

const tempDirs: string[] = [];

function makeTempFile(name = 'state.json'): string {
  const directory = mkdtempSync(join(tmpdir(), 'mw-web-perf-config-'));
  tempDirs.push(directory);
  const path = join(directory, name);
  writeFileSync(path, '{"cookies":[],"origins":[]}');
  return path;
}

afterEach(() => {
  while (tempDirs.length > 0) {
    rmSync(tempDirs.pop() ?? '', { recursive: true, force: true });
  }
});

describe('loadPerfConfig', () => {
  it('requires an explicit HTTPS origin-root base URL', () => {
    expect(() => loadPerfConfig({})).toThrow(PerfConfigError);
    expect(() => loadPerfConfig({ PERF_BASE_URL: 'http://example.test' })).toThrow(/https/);
    expect(() => loadPerfConfig({ PERF_BASE_URL: 'https://u:p@example.test' })).toThrow(
      /credentials/,
    );
    expect(() => loadPerfConfig({ PERF_BASE_URL: 'https://example.test/?x=1' })).toThrow(
      /query or fragment/,
    );
    expect(() => loadPerfConfig({ PERF_BASE_URL: 'https://example.test/app' })).toThrow(
      /origin root/,
    );
  });

  it('applies bounded defaults and deterministic output paths', () => {
    const config = loadPerfConfig({
      PERF_BASE_URL: 'https://example.test/',
      PERF_RUN_ID: 'baseline-1',
    });
    expect(config.baseUrl).toBe('https://example.test');
    expect(config.baseOrigin).toBe('https://example.test');
    expect(config.runId).toBe('baseline-1');
    expect(config.repetitions).toBe(3);
    expect(config.idleWaitMs).toBe(60_000);
    expect(config.idleRepetitions).toBe(1);
    expect(config.outputDir).toBe(join(WORKSPACE_ROOT, 'dist/performance', 'baseline-1'));
    expect(config.authStorageState).toBeNull();
    expect(config.deploymentRevision).toBeNull();
    expect(config.telemetryFile).toBeNull();
  });

  it('parses explicit bounded options and optional metadata', () => {
    const config = loadPerfConfig({
      PERF_BASE_URL: 'https://example.test',
      PERF_RUN_ID: 'after_2',
      PERF_OUTPUT_DIR: '/tmp/perf-out',
      PERF_REPETITIONS: '5',
      PERF_IDLE_WAIT_MS: '0',
      PERF_IDLE_REPETITIONS: '2',
      PERF_ACTION_TIMEOUT_MS: '5000',
      PERF_NAVIGATION_TIMEOUT_MS: '45000',
      PERF_DEPLOYMENT_REVISION: 'ABCDEF1234567',
      PERF_DEPLOYMENT_ENVIRONMENT: 'DEV',
      PERF_TELEMETRY_FILE: 'telemetry.json',
    });
    expect(config.outputDir).toBe('/tmp/perf-out');
    expect(config.repetitions).toBe(5);
    expect(config.idleWaitMs).toBe(0);
    expect(config.idleRepetitions).toBe(2);
    expect(config.actionTimeoutMs).toBe(5000);
    expect(config.navigationTimeoutMs).toBe(45000);
    expect(config.deploymentRevision).toBe('abcdef1234567');
    expect(config.deploymentEnvironment).toBe('dev');
    expect(config.telemetryFile).toBe(join(WORKSPACE_ROOT, 'telemetry.json'));
  });

  it.each([
    [{ PERF_REPETITIONS: '0' }, /PERF_REPETITIONS/],
    [{ PERF_REPETITIONS: '11' }, /PERF_REPETITIONS/],
    [{ PERF_REPETITIONS: 'three' }, /PERF_REPETITIONS/],
    [{ PERF_IDLE_WAIT_MS: '300001' }, /PERF_IDLE_WAIT_MS/],
    [{ PERF_DEPLOYMENT_REVISION: 'main' }, /PERF_DEPLOYMENT_REVISION/],
    [{ PERF_DEPLOYMENT_ENVIRONMENT: 'bad env' }, /PERF_DEPLOYMENT_ENVIRONMENT/],
    [{ PERF_RUN_ID: '../secret' }, /PERF_RUN_ID/],
  ])('rejects invalid input %o', (environment, pattern) => {
    expect(() => loadPerfConfig({ PERF_BASE_URL: 'https://example.test', ...environment })).toThrow(
      pattern,
    );
  });

  it('accepts owner-provided auth state only outside the repository', () => {
    const outside = makeTempFile();
    const config = loadPerfConfig({
      PERF_BASE_URL: 'https://example.test',
      PERF_AUTH_STORAGE_STATE: outside,
    });
    expect(config.authStorageState).toBe(outside);

    expect(() =>
      loadPerfConfig({
        PERF_BASE_URL: 'https://example.test',
        PERF_AUTH_STORAGE_STATE: join(WORKSPACE_ROOT, 'package.json'),
      }),
    ).toThrow(/outside the repository/);
    expect(() =>
      loadPerfConfig({
        PERF_BASE_URL: 'https://example.test',
        PERF_AUTH_STORAGE_STATE: '/tmp/does-not-exist-mw-perf-state.json',
      }),
    ).toThrow(/existing file/);
  });
});
