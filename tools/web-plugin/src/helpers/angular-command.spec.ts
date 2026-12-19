import { describe, expect, it } from 'vitest';
import { buildAngularArgs } from './angular-command.js';

describe('buildAngularArgs', () => {
  it('builds with no options', () => {
    expect(buildAngularArgs('build', {})).toEqual(['build']);
  });

  it('passes the Angular build configuration', () => {
    expect(buildAngularArgs('build', { configuration: 'development' })).toEqual([
      'build',
      '--configuration',
      'development',
    ]);
  });

  it('serves with configuration and port options', () => {
    expect(buildAngularArgs('serve', { configuration: 'development', port: 4200 })).toEqual([
      'serve',
      '--configuration',
      'development',
      '--port',
      '4200',
    ]);
  });

  it('does not pass the serve port to build', () => {
    expect(buildAngularArgs('build', { port: 4200 })).toEqual(['build']);
  });

  it('runs tests without watch by default', () => {
    expect(buildAngularArgs('test', {})).toEqual(['test', '--watch=false']);
  });

  it('passes the watch and coverage options to test', () => {
    expect(
      buildAngularArgs('test', {
        watch: true,
        coverage: true,
        runnerConfig: '../../vitest.apps.config.ts',
      }),
    ).toEqual([
      'test',
      '--watch=true',
      '--coverage',
      '--coverage-reporters=lcov',
      '--coverage-reporters=json-summary',
      '--runner-config=../../vitest.apps.config.ts',
    ]);
  });
});
