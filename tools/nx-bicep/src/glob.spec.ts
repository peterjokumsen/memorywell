import { describe, expect, it } from 'vitest';
import { globToRegExp, matchesAnyGlob, matchesGlob, validateGlob } from './glob.js';

describe('glob validation', () => {
  it('accepts relative bicep ownership patterns', () => {
    for (const pattern of [
      '**/*.bicep',
      '**/*.bicepparam',
      'modules/**/*.bicep',
      '**/node_modules/**',
      'entry.bicep',
      'legacy/old-*.bicep',
      '{one,two}/*.bicep',
    ]) {
      expect(validateGlob(pattern), pattern).toBeNull();
    }
  });

  it('rejects absolute, backslash, parent and malformed double-star patterns', () => {
    expect(validateGlob('')).toContain('empty');
    expect(validateGlob('/infra/*.bicep')).toContain('relative');
    expect(validateGlob('modules\\*.bicep')).toContain('backslashes');
    expect(validateGlob('../outside.bicep')).toContain('..');
    expect(validateGlob('**.bicep')).toContain('**');
    expect(validateGlob('foo**')).toContain('**');
    expect(validateGlob('a/{one,two')).toContain('braces');
  });
});

describe('glob matching', () => {
  it('matches single and double star segments', () => {
    expect(matchesGlob('main.bicep', '**/*.bicep')).toBe(true);
    expect(matchesGlob('modules/storage.bicep', '**/*.bicep')).toBe(true);
    expect(matchesGlob('modules/nested/storage.bicep', '**/*.bicep')).toBe(true);
    expect(matchesGlob('main.bicep', '*.bicep')).toBe(true);
    expect(matchesGlob('modules/storage.bicep', '*.bicep')).toBe(false);
    expect(matchesGlob('modules/storage.bicep', 'modules/**/*.bicep')).toBe(true);
    expect(matchesGlob('modules/a/b/storage.bicep', 'modules/**/*.bicep')).toBe(true);
    expect(matchesGlob('other/storage.bicep', 'modules/**/*.bicep')).toBe(false);
  });

  it('supports brace alternatives and question marks', () => {
    expect(matchesGlob('one/a.bicep', '{one,two}/*.bicep')).toBe(true);
    expect(matchesGlob('two/a.bicep', '{one,two}/*.bicep')).toBe(true);
    expect(matchesGlob('three/a.bicep', '{one,two}/*.bicep')).toBe(false);
    expect(matchesGlob('a1.bicep', 'a?.bicep')).toBe(true);
    expect(matchesGlob('a12.bicep', 'a?.bicep')).toBe(false);
  });

  it('does not let single star cross path separators', () => {
    expect(matchesGlob('modules/storage.bicep', 'modules/*.bicep')).toBe(true);
    expect(matchesGlob('modules/nested/storage.bicep', 'modules/*.bicep')).toBe(false);
  });

  it('matches any of the provided patterns', () => {
    expect(matchesAnyGlob('modules/storage.bicep', ['legacy/**', 'modules/**'])).toBe(true);
    expect(matchesAnyGlob('main.bicep', ['legacy/**', 'modules/**'])).toBe(false);
  });

  it('anchors compiled regular expressions', () => {
    expect(globToRegExp('modules/*.bicep').test('modules/storage.bicep')).toBe(true);
    expect(globToRegExp('modules/*.bicep').test('prefix/modules/storage.bicep')).toBe(false);
  });
});
