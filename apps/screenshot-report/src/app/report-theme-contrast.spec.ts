import { existsSync, readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';

const sharedThemePath = [
  resolve(process.cwd(), 'src/report-theme.css'),
  resolve(process.cwd(), 'apps/screenshot-report/src/report-theme.css'),
  resolve(
    process.cwd(),
    '../../tools/memwell-cli/internal/screenshotreport/assets/report-theme.css',
  ),
].find(existsSync);
const globalStylesPath = [
  resolve(process.cwd(), 'src/styles.scss'),
  resolve(process.cwd(), 'apps/screenshot-report/src/styles.scss'),
].find(existsSync);
if (!sharedThemePath) throw new Error('Could not locate shared report theme stylesheet');
if (!globalStylesPath) throw new Error('Could not locate screenshot-report styles.scss');
const stylesheet = readFileSync(sharedThemePath, 'utf8');
const globalStyles = readFileSync(globalStylesPath, 'utf8');

function tokenBlock(start: string, end?: string): Record<string, string> {
  const startIndex = stylesheet.indexOf(start);
  expect(startIndex).toBeGreaterThanOrEqual(0);
  const endIndex = end === undefined ? stylesheet.length : stylesheet.indexOf(end, startIndex);
  expect(endIndex).toBeGreaterThan(startIndex);
  const tokens: Record<string, string> = {};
  for (const match of stylesheet
    .slice(startIndex, endIndex)
    .matchAll(/--report-[a-z0-9-]+:\s*(#[0-9a-f]{6});/gi)) {
    tokens[match[0].split(':')[0].trim()] = match[1];
  }
  return tokens;
}

function luminance(hex: string): number {
  const channels = [1, 3, 5].map((index) => Number.parseInt(hex.slice(index, index + 2), 16) / 255);
  const linear = channels.map((value) =>
    value <= 0.03928 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4,
  );
  return 0.2126 * linear[0] + 0.7152 * linear[1] + 0.0722 * linear[2];
}

function contrast(foreground: string, background: string): number {
  const lighter = Math.max(luminance(foreground), luminance(background));
  const darker = Math.min(luminance(foreground), luminance(background));
  return (lighter + 0.05) / (darker + 0.05);
}

const light = tokenBlock(':root {', ":root[data-report-theme='dark']");
const dark = tokenBlock(
  ":root[data-report-theme='dark'] {",
  '@media (prefers-color-scheme: dark) {',
);
const mediaDark = tokenBlock('@media (prefers-color-scheme: dark) {');

const CONTRAST_PAIRS: Array<[string, string, string]> = [
  ['report text on page background', '--report-text', '--report-bg'],
  ['report text on surface', '--report-text', '--report-surface'],
  ['muted text on surface', '--report-text-muted', '--report-surface'],
  ['muted text on page background', '--report-text-muted', '--report-bg'],
  ['primary action text', '--report-primary-contrast', '--report-primary'],
  ['primary link on surface', '--report-primary', '--report-surface'],
  ['changed status', '--report-status-changed-fg', '--report-status-changed-bg'],
  ['new status', '--report-status-new-fg', '--report-status-new-bg'],
  ['removed status', '--report-status-removed-fg', '--report-status-removed-bg'],
  ['unchanged status', '--report-status-unchanged-fg', '--report-status-unchanged-bg'],
  ['missing status', '--report-status-missing-fg', '--report-status-missing-bg'],
  ['warning notice', '--report-notice-warning-fg', '--report-notice-warning-bg'],
  ['error notice', '--report-notice-error-fg', '--report-notice-error-bg'],
];

describe('report theme tokens', () => {
  it('defines shared report-local typography, spacing, border, surface and status tokens', () => {
    for (const token of [
      '--report-font-sans',
      '--report-font-size-base',
      '--report-space-4',
      '--report-radius-md',
      '--report-border-width',
      '--report-bg',
      '--report-surface',
    ]) {
      expect(stylesheet).toContain(`${token}:`);
    }
    for (const token of [
      '--report-text',
      '--report-text-muted',
      '--report-primary',
      '--report-status-changed-fg',
      '--report-status-new-fg',
      '--report-status-removed-fg',
      '--report-status-unchanged-fg',
      '--report-status-missing-fg',
    ]) {
      expect(light[token]).toMatch(/^#[0-9a-f]{6}$/i);
      expect(dark[token]).toMatch(/^#[0-9a-f]{6}$/i);
    }
  });

  it('keeps semantic text and status pairs at WCAG AA contrast in both themes', () => {
    for (const [themeName, tokens] of [
      ['light', light],
      ['dark', dark],
    ] as const) {
      for (const [label, foreground, background] of CONTRAST_PAIRS) {
        expect(tokens[foreground], `${themeName} ${foreground}`).toBeDefined();
        expect(tokens[background], `${themeName} ${background}`).toBeDefined();
        const ratio = contrast(tokens[foreground], tokens[background]);
        expect(ratio, `${themeName} ${label} (${ratio.toFixed(2)}:1)`).toBeGreaterThanOrEqual(4.5);
      }
    }
  });

  it('keeps system-preference fallback tokens aligned with the explicit dark theme', () => {
    expect(Object.keys(dark).length).toBeGreaterThan(0);
    expect(mediaDark).toEqual(dark);
  });

  it('keeps report theme styling from tinting screenshot images', () => {
    expect(stylesheet).not.toMatch(/img[^}]*filter\s*:/i);
    expect(stylesheet).not.toMatch(/filter\s*:\s*(invert|hue-rotate|sepia|grayscale)/i);
    expect(globalStyles).not.toMatch(/filter\s*:\s*(invert|hue-rotate|sepia|grayscale)/i);
  });
});
